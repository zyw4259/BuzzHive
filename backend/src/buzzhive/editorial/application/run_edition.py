"""用例：生成一版解读。流水线的六步在这里串起来（设计文档 6.5 节）。

    取材 → 聚合评分 → 选稿 → 撰写与校对 → 排版 → 发表

前三步只用规则，撰写交给 Composer（模型，不行就降级为模板），排版交给 ReportRenderer，
稿件和排好的 PDF 在同一个事务里发表，并登记领域事件。
进度随时写到这一版自己的行上，页面经接口读到。
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from buzzhive.editorial.application.compose import Composer
from buzzhive.editorial.application.ports import (
    EditionQuery,
    EditorialUowFactory,
    Harvest,
    ProgressBoard,
    ProjectDocuments,
    ReportRenderer,
    StorySource,
)
from buzzhive.editorial.domain.draft import Review, preview
from buzzhive.editorial.domain.edition import Edition, EditionStatus, Manuscript, Report
from buzzhive.editorial.domain.errors import NoMaterial, Superseded, TypesettingError
from buzzhive.editorial.domain.material import (
    Dossier,
    material_limit,
    number,
    select,
    summarize,
)
from buzzhive.editorial.domain.period import EditionKind
from buzzhive.editorial.domain.report import build_report
from buzzhive.editorial.domain.scope import ScopeKind
from buzzhive.editorial.events import EditionPublished
from buzzhive.shared.clock import Clock

log = logging.getLogger(__name__)

DEFAULT_LEASE = timedelta(minutes=3)
PREVIEW_INTERVAL = 0.4  # 写到一半的稿件，每隔多少秒往进度里更新一次


class RunEdition:
    def __init__(
        self,
        *,
        uow_factory: EditorialUowFactory,
        stories: StorySource,
        composer: Composer,
        renderer: ReportRenderer,
        progress: ProgressBoard,
        queries: EditionQuery,
        clock: Clock,
        tz: ZoneInfo,
        model_name: str | None,
        project_documents: ProjectDocuments | None = None,
        lease: timedelta = DEFAULT_LEASE,
        preview_interval: float = PREVIEW_INTERVAL,
    ) -> None:
        self._uow_factory = uow_factory
        self._stories = stories
        self._composer = composer
        self._renderer = renderer
        self._progress = progress
        self._queries = queries
        self._clock = clock
        self._tz = tz
        self._model_name = model_name
        self._project_documents = project_documents
        self._lease = lease
        self._preview_interval = preview_interval

    async def execute(self, edition: Edition) -> None:
        """跑完流水线。edition 必须是刚被领取的（生成中）。

        任何一步出了意外，都把这一版放回队列等下一次领取；次数用完才判为失败。
        """
        reporter = _Reporter(
            self._progress, edition, self._lease, self._preview_interval, self._model_name
        )
        try:
            dossier = await self._gather(edition, reporter)
            manuscript = await self._write(dossier, reporter)
            stamp = self._clock.now()  # 报告上印的发表时间，和库里记的是同一个
            report = await self._typeset(edition, dossier, manuscript, stamp, reporter)
            await self._publish(edition, dossier, manuscript, report, stamp)
        except asyncio.CancelledError:
            # 进程要退出了：把这一版放回队列，别的执行器马上就能接手，不必等租期到期
            await asyncio.shield(self._settle(edition, "执行器停止，等待重新领取", retry=True))
            raise
        except Superseded:
            # 租期过了、已被别的执行器接手：这一次的结果不要了，也不去动那一行
            log.warning(
                "%s %s 第 %d 版已不归本次执行所有，停止（领取次数 %d）",
                edition.scope.key,
                edition.period.key,
                edition.revision,
                edition.attempts,
            )
        except (NoMaterial, TypesettingError) as exc:
            # 没有素材、排不出版：再跑一遍结果也一样，不重试（重试还要再花一次模型的钱）
            await self._settle(edition, str(exc), retry=False)
        except Exception as exc:
            log.exception(
                "生成 %s %s 第 %d 版时出错", edition.scope.key, edition.period.key, edition.revision
            )
            await self._settle(edition, f"{type(exc).__name__}: {exc}"[:500], retry=True)

    # ------------------------------------------------------------ 取材、聚合、选稿

    async def _gather(self, edition: Edition, reporter: _Reporter) -> Dossier:
        now = self._clock.now()
        period = edition.period
        cutoff = period.cutoff(now)

        await reporter.enter("gather")
        harvest = await self._stories.harvest(edition.scope, period, cutoff)
        await reporter.gathered(harvest)
        if not harvest.candidates:
            raise NoMaterial("这段时间没有采集到任何内容")

        await reporter.enter("select")
        selected = select(
            harvest.candidates,
            material_limit(edition.scope, period.kind),
            by_category=edition.scope.kind is ScopeKind.ALL,
        )
        dossier = Dossier(
            scope=edition.scope,
            scope_label=edition.scope_label,
            period=period,
            cutoff=cutoff,
            final=period.closed(now),
            materials=number(selected),
            stats=summarize(
                harvest.candidates,
                selected,
                period=period,
                feeds=harvest.feeds,
                snapshots=harvest.snapshots,
                entries=harvest.entries,
            ),
        )
        await reporter.selected(dossier)
        if dossier.scope.is_project_guide and self._project_documents is not None:
            names = [m.story.title for m in dossier.materials]
            docs = await self._project_documents.excerpts(names)
            dossier = replace(
                dossier,
                materials=tuple(
                    replace(m, readme=docs.get(m.story.title)) for m in dossier.materials
                ),
            )
        return dossier

    # ------------------------------------------------------------ 撰写与校对

    async def _write(self, dossier: Dossier, reporter: _Reporter) -> Manuscript:
        daily_notes: dict[str, tuple[str, str]] = {}
        if dossier.period.kind is EditionKind.WEEKLY and not dossier.scope.is_project_guide:
            # 周报在日报之上再归纳一层：那几天发表过的日报，把标题和导语附给模型
            keys = [day.key for day in dossier.period.days(self._tz)]
            briefs = await self._queries.latest(dossier.scope.key, EditionKind.DAILY, keys)
            daily_notes = {
                key: (brief.headline, brief.lead)
                for key, brief in briefs.items()
                if brief.status == EditionStatus.PUBLISHED and brief.headline and brief.lead
            }

        await reporter.enter("write")
        async with reporter.streaming():
            manuscript = await self._composer.write(dossier, reporter, daily_notes=daily_notes)
        await reporter.written(manuscript)
        return manuscript

    # ------------------------------------------------------------ 排版

    async def _typeset(
        self,
        edition: Edition,
        dossier: Dossier,
        manuscript: Manuscript,
        stamp: datetime,
        reporter: _Reporter,
    ) -> Report:
        await reporter.enter("typeset")
        document = build_report(
            scope_label=edition.scope_label,
            project_guide=dossier.scope.is_project_guide,
            period=dossier.period,
            revision=edition.revision,
            final=dossier.final,
            cutoff=dossier.cutoff,
            published_at=stamp,
            draft=manuscript.draft,
            materials=dossier.materials,
            stats=dossier.stats,
            writer=manuscript.writer,
            model=manuscript.model,
            usage=manuscript.usage,
            notes=manuscript.notes,
            tz=self._tz,
        )
        # 排版是一段纯计算，放到线程里，不占着事件循环（接口进程里也跑着执行器）
        report = await asyncio.to_thread(self._renderer.render, document)
        await reporter.typeset(report)
        return report

    # ------------------------------------------------------------ 发表

    async def _publish(
        self,
        edition: Edition,
        dossier: Dossier,
        manuscript: Manuscript,
        report: Report,
        now: datetime,
    ) -> None:
        async with self._uow_factory() as uow:
            current = await uow.editions.get(edition.id, for_update=True)
            if not _still_mine(current, edition):
                log.warning("这一版已被别的执行器接手，放弃本次结果 id=%s", edition.id)
                return
            assert current is not None
            current.publish(now, dossier, manuscript, report.info)
            await uow.editions.save(current)
            await uow.editions.attach_report(current.id, report, now)
            uow.add_event(
                EditionPublished(
                    occurred_at=now,
                    edition_id=current.id,
                    scope=current.scope.key,
                    kind=current.period.kind.value,
                    period_key=current.period.key,
                    revision=current.revision,
                    headline=manuscript.draft.headline,
                    final=dossier.final,
                    published_at=now,
                )
            )
            await uow.commit()
        log.info(
            "发表 %s %s 第 %d 版：%s（%s，%d 件素材，PDF %d 页）",
            edition.scope.key,
            edition.period.key,
            edition.revision,
            manuscript.draft.headline,
            manuscript.model or "模板",
            len(dossier.materials),
            report.pages,
        )

    async def _settle(self, edition: Edition, error: str, *, retry: bool) -> None:
        """没能发表：按情况放回队列或判为失败。"""
        try:
            async with self._uow_factory() as uow:
                current = await uow.editions.get(edition.id, for_update=True)
                if not _still_mine(current, edition):
                    return
                assert current is not None
                now = self._clock.now()
                if retry:
                    current.release(now, error)
                else:
                    current.fail(now, error)
                await uow.editions.save(current)
                await uow.commit()
        except Exception:
            # 连状态都写不回去（多半是数据库不可用）：租期到期后会被重新领取
            log.exception("无法记录这一版的失败 id=%s", edition.id)


def _still_mine(current: Edition | None, claimed: Edition) -> bool:
    """这一版是否仍归本次执行所有。

    领取次数相当于栅栏令牌：本次执行太慢、租期过了，别的执行器重新领取时次数会加一，
    迟到的这一次就不该再写回任何东西。
    """
    return (
        current is not None
        and current.status is EditionStatus.RUNNING
        and current.attempts == claimed.attempts
    )


class _Reporter:
    """把流水线各步的读数、写到一半的稿件送上进度板。

    阶段切换立即写；模型流式输出期间由一个小循环定时写，免得每来一个字就写一次库。
    """

    def __init__(
        self,
        board: ProgressBoard,
        edition: Edition,
        lease: timedelta,
        interval: float,
        model_name: str | None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._board = board
        self._edition_id = edition.id
        self._attempt = edition.attempts
        self._superseded = False
        self._lease = lease
        self._interval = interval
        self._model_name = model_name
        self._monotonic = monotonic
        self._stage = "gather"
        self._steps: dict[str, dict[str, Any]] = {}
        self._preview: dict[str, Any] | None = None
        self._note: str | None = None
        self._text = ""
        self._round = 0
        self._dirty = False
        self._started = monotonic()

    async def enter(self, stage: str) -> None:
        self._stage = stage
        await self._post()

    async def gathered(self, harvest: Harvest) -> None:
        self._steps["gather"] = {
            "feeds": harvest.feeds,
            "snapshots": harvest.snapshots,
            "entries": harvest.entries,
        }
        self._steps["cluster"] = {
            "stories": len(harvest.candidates),
            "multi_source": sum(1 for candidate in harvest.candidates if candidate.sources > 1),
        }
        await self._post()

    async def selected(self, dossier: Dossier) -> None:
        self._steps["select"] = {"selected": len(dossier.materials)}
        await self._post()

    @contextlib.asynccontextmanager
    async def streaming(self) -> AsyncGenerator[None]:
        """模型输出期间，定时把写到一半的稿件送上进度板。"""
        pump = asyncio.create_task(self._pump())
        try:
            yield
        finally:
            pump.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump

    async def _pump(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            if self._dirty:
                self._dirty = False
                self._refresh_preview()
                try:
                    await self._post()
                except Superseded:
                    # 这里是后台的小循环，抛出去没人接。记在 _superseded 上：
                    # 模型吐出下一段文字时 drafting() 会把它抛给撰稿的那一边，流随即中断
                    return

    # --- WritingObserver

    def drafting(self, round_no: int, text: str) -> None:
        if self._superseded:
            raise Superseded("这一版已被别的执行器接手")
        if round_no != self._round or self._stage != "write":
            self._round = round_no
            self._stage = "write"
            self._note = None if round_no == 0 else f"正在按校对意见重写（第 {round_no} 次）"
        self._text = text
        self._dirty = True

    async def reviewed(self, round_no: int, outcome: Review) -> None:
        self._dirty = False
        self._refresh_preview()
        self._stage = "review"
        self._steps["review"] = {
            "round": round_no,
            "errors": len(outcome.errors),
            "warnings": len(outcome.warnings),
        }
        await self._post()

    async def written(self, manuscript: Manuscript) -> None:
        self._stage = "review"
        self._note = None
        self._steps.setdefault("review", {})["citations"] = len(manuscript.draft.refs)
        self._steps["write"] = {
            **self._steps.get("write", {}),
            "writer": manuscript.writer.value,
            "calls": manuscript.usage.calls,
        }
        await self._post()

    async def typeset(self, report: Report) -> None:
        self._steps["typeset"] = {"pages": report.pages, "bytes": len(report.pdf)}
        await self._post()

    # --- 内部

    def _refresh_preview(self) -> None:
        parsed = preview(self._text)
        if parsed is not None:
            self._preview = parsed
        self._steps["write"] = {
            "model": self._model_name,
            "chars": len(self._text),
            "round": self._round,
        }

    async def _post(self) -> None:
        progress: dict[str, Any] = {
            "steps": self._steps,
            "preview": self._preview,
            "note": self._note,
            "elapsed_ms": int((self._monotonic() - self._started) * 1000),
        }
        try:
            mine = await self._board.post(
                self._edition_id,
                attempt=self._attempt,
                stage=self._stage,
                progress=progress,
                lease=self._lease,
            )
        except Exception:
            # 进度写不上（多半是数据库一时不可用）不影响生成本身
            log.warning("进度写入失败 id=%s", self._edition_id, exc_info=True)
            return
        if not mine:
            self._superseded = True
            raise Superseded("这一版已被别的执行器接手")
