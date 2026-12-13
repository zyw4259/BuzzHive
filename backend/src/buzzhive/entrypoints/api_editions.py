"""HTTP 接口：解读（日报、周报）。见设计文档 6.5、8.1 节。

生成是后台任务：POST 只登记一版并立刻返回，进度经 SSE 推给页面。
成品是一份 PDF 报告，从 /editions/{id}/report.pdf 取。
"""

import asyncio
import json
from collections.abc import AsyncGenerator
from datetime import date, datetime
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from buzzhive.editorial.application.ports import EditionBrief, ProgressSnapshot
from buzzhive.editorial.application.request_edition import (
    Slot,
    resolve_period,
    resolve_scope,
)
from buzzhive.editorial.domain.draft import Draft
from buzzhive.editorial.domain.edition import Edition, ReportInfo
from buzzhive.editorial.domain.errors import RequestRefused
from buzzhive.editorial.domain.material import Material, WindowStats
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.report import file_name
from buzzhive.editorial.domain.scope import ScopeInfo
from buzzhive.entrypoints.bootstrap import Container
from buzzhive.entrypoints.deps import ContainerDep

SSE_INTERVAL = 0.4  # 多久读一次进度
SSE_HEARTBEAT = 15.0  # 没有变化时多久发一次心跳，免得中间的代理把连接掐掉

# ---------------------------------------------------------------- 响应模型


class ScopeOut(BaseModel):
    key: str  # all、category:tech、source:weibo
    kind: str  # all、category、source
    value: str | None
    label: str  # 全网、技术、微博
    category: str | None  # 平台所属的领域；全网为空
    sources: int  # 包含几个平台


class PeriodOut(BaseModel):
    kind: EditionKind
    key: str  # 2026-12-12 或 2026-W50
    label: str  # 2026年12月12日 星期六
    first_day: date
    last_day: date
    start: datetime
    end: datetime


class ReportOut(BaseModel):
    """排好的 PDF 报告。地址是相对路径，直接拿去当链接用。"""

    pages: int
    size: int  # 字节
    url: str  # 在浏览器里打开
    download_url: str  # 存成文件
    cover_url: str  # 第一页的预览图（PNG）


class EditionBriefOut(BaseModel):
    id: UUID
    scope_key: str
    scope_label: str
    kind: EditionKind
    period_key: str
    revision: int
    status: str  # queued、running、published、failed
    final: bool  # 档期结束后生成的才是定稿
    headline: str | None
    lead: str | None
    writer: str | None  # model 或 template
    model: str | None
    report: ReportOut | None  # 发表了的版本才有
    requested_at: datetime
    finished_at: datetime | None


class AppearanceOut(BaseModel):
    source_slug: str
    source_name: str
    feed_slug: str
    feed_name: str
    feed_kind: str
    category: str
    item_id: UUID
    title: str
    url: str
    excerpt: str | None
    best_rank: int | None  # 档期内的最高位次
    hours: float  # 档期内在榜的小时数
    label: str | None  # 平台自带的标记
    heat: float | None  # 平台自己的热度数值
    heat_label: str | None


class MaterialOut(BaseModel):
    ref: str  # S1、S2……正文里用它指回素材
    title: str
    heat: int  # 0 到 100：档期内的最高热度
    sources: int
    hours: float
    first_seen_at: datetime
    last_seen_at: datetime
    appearances: list[AppearanceOut]


class SectionOut(BaseModel):
    title: str
    kicker: str
    paragraphs: list[str]  # 文字里带 [S3] 这样的素材编号
    refs: list[str]  # 这一栏用到的素材，按出现的先后


class ContentOut(BaseModel):
    headline: str
    lead: str
    highlights: list[str]
    sections: list[SectionOut]
    watch: list[str]
    refs: list[str]  # 全文用到的素材


class SourceTallyOut(BaseModel):
    source_slug: str
    source_name: str
    category: str
    stories: int  # 档期内这个平台上的事件数
    selected: int  # 其中入选的件数


class RhythmPointOut(BaseModel):
    at: datetime  # 时间桶的起点
    stories: int  # 这段时间里新出现的事件数


class StatsOut(BaseModel):
    feeds: int
    sources: int
    snapshots: int
    entries: int
    stories: int
    multi_source: int
    selected: int
    by_source: list[SourceTallyOut]
    rhythm: list[RhythmPointOut]  # 不含空桶
    bucket_seconds: int
    carried: int  # 档期开始时已经在榜上的事件数，不计入 rhythm


class UsageOut(BaseModel):
    calls: int
    prompt_tokens: int
    completion_tokens: int
    duration_ms: int


class PreviewSectionOut(BaseModel):
    title: str = ""
    kicker: str = ""
    paragraphs: list[str] = []


class PreviewOut(BaseModel):
    """模型写到一半的稿件。没写到的部分是空的。"""

    headline: str = ""
    lead: str = ""
    highlights: list[str] = []
    sections: list[PreviewSectionOut] = []
    watch: list[str] = []


class ProgressOut(BaseModel):
    """生成进度。SSE 推送的每条消息也是这个结构。"""

    status: str
    stage: str | None  # gather、select、write、review、typeset
    seq: int
    steps: dict[str, dict[str, Any]]  # 各步的读数
    preview: PreviewOut | None
    note: str | None
    elapsed_ms: int | None
    error: str | None


class EditionOut(BaseModel):
    id: UUID
    scope_key: str
    scope_label: str
    period: PeriodOut
    revision: int
    status: str
    final: bool
    cutoff: datetime | None  # 素材截至
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    writer: str | None
    model: str | None
    prompt_version: str | None
    usage: UsageOut | None
    notes: list[str]  # 校对提醒与降级原因
    error: str | None
    report: ReportOut | None  # 排好的 PDF；发表了才有
    content: ContentOut | None
    materials: list[MaterialOut]
    stats: StatsOut | None
    progress: ProgressOut | None  # 只在排队或生成中时有
    revisions: list[EditionBriefOut]  # 这一期的全部版本，新的在前


class SlotOut(BaseModel):
    period: PeriodOut
    entries: int  # 那段时间在榜的条目数；0 表示没有数据
    closed: bool
    edition: EditionBriefOut | None


class ShelfOut(BaseModel):
    scope: ScopeOut
    daily: list[SlotOut]  # 由远到近，最后一格是今天
    weekly: list[SlotOut]


class EditorialOut(BaseModel):
    model: str | None  # 已配置的模型名；没有配置时为空，解读退回规则模板
    timezone: str
    today: PeriodOut
    this_week: PeriodOut
    scopes: list[ScopeOut]


class EditionRequestIn(BaseModel):
    scope: str = "all"
    kind: EditionKind
    period: str


# ---------------------------------------------------------------- 转换


def _scope_out(info: ScopeInfo) -> ScopeOut:
    return ScopeOut(
        key=info.scope.key,
        kind=info.scope.kind.value,
        value=info.scope.value,
        label=info.label,
        category=info.category,
        sources=info.sources,
    )


def _period_out(period: Period) -> PeriodOut:
    return PeriodOut(
        kind=period.kind,
        key=period.key,
        label=period.label,
        first_day=period.first_day,
        last_day=period.last_day,
        start=period.start,
        end=period.end,
    )


def _report_out(edition_id: UUID, info: ReportInfo | None) -> ReportOut | None:
    if info is None:
        return None
    base = f"/api/v1/editions/{edition_id}"
    return ReportOut(
        pages=info.pages,
        size=info.size,
        url=f"{base}/report.pdf",
        download_url=f"{base}/report.pdf?download=1",
        cover_url=f"{base}/cover.png",
    )


def _brief_out(brief: EditionBrief) -> EditionBriefOut:
    return EditionBriefOut(
        id=brief.id,
        scope_key=brief.scope_key,
        scope_label=brief.scope_label,
        kind=brief.kind,
        period_key=brief.period_key,
        revision=brief.revision,
        status=brief.status,
        final=brief.final,
        headline=brief.headline,
        lead=brief.lead,
        writer=brief.writer,
        model=brief.model,
        report=_report_out(brief.id, brief.report),
        requested_at=brief.requested_at,
        finished_at=brief.finished_at,
    )


def _content_out(draft: Draft) -> ContentOut:
    return ContentOut(
        headline=draft.headline,
        lead=draft.lead,
        highlights=list(draft.highlights),
        sections=[
            SectionOut(
                title=section.title,
                kicker=section.kicker,
                paragraphs=list(section.paragraphs),
                refs=section.refs,
            )
            for section in draft.sections
        ],
        watch=list(draft.watch),
        refs=draft.refs,
    )


def _material_out(material: Material) -> MaterialOut:
    story = material.story
    return MaterialOut(
        ref=material.ref,
        title=story.title,
        heat=story.heat,
        sources=story.sources,
        hours=story.hours,
        first_seen_at=story.first_seen_at,
        last_seen_at=story.last_seen_at,
        appearances=[
            AppearanceOut.model_validate(item, from_attributes=True) for item in story.appearances
        ],
    )


def _stats_out(stats: WindowStats) -> StatsOut:
    return StatsOut(
        feeds=stats.feeds,
        sources=stats.sources,
        snapshots=stats.snapshots,
        entries=stats.entries,
        stories=stats.stories,
        multi_source=stats.multi_source,
        selected=stats.selected,
        by_source=[
            SourceTallyOut.model_validate(tally, from_attributes=True) for tally in stats.by_source
        ],
        rhythm=[RhythmPointOut(at=at, stories=count) for at, count in stats.rhythm],
        bucket_seconds=stats.bucket_seconds,
        carried=stats.carried,
    )


def _progress_out(snapshot: ProgressSnapshot) -> ProgressOut:
    progress = snapshot.progress
    preview = progress.get("preview")
    return ProgressOut(
        status=snapshot.status,
        stage=snapshot.stage,
        seq=snapshot.seq,
        steps=progress.get("steps") or {},
        preview=None if preview is None else PreviewOut.model_validate(preview),
        note=progress.get("note"),
        elapsed_ms=progress.get("elapsed_ms"),
        error=snapshot.error,
    )


def _slot_out(slot: Slot) -> SlotOut:
    return SlotOut(
        period=_period_out(slot.period),
        entries=slot.entries,
        closed=slot.closed,
        edition=None if slot.edition is None else _brief_out(slot.edition),
    )


async def _edition_out(c: Container, edition: Edition) -> EditionOut:
    progress = await c.editions.progress(edition.id) if edition.active else None
    revisions = await c.editions.revisions(
        edition.scope.key, edition.period.kind, edition.period.key
    )
    return EditionOut(
        id=edition.id,
        scope_key=edition.scope.key,
        scope_label=edition.scope_label,
        period=_period_out(edition.period),
        revision=edition.revision,
        status=edition.status.value,
        final=edition.final,
        cutoff=edition.cutoff,
        requested_at=edition.requested_at,
        started_at=edition.started_at,
        finished_at=edition.finished_at,
        writer=None if edition.writer is None else edition.writer.value,
        model=edition.model,
        prompt_version=edition.prompt_version,
        usage=(
            None
            if edition.usage is None
            else UsageOut.model_validate(edition.usage, from_attributes=True)
        ),
        notes=list(edition.notes),
        error=edition.error,
        report=_report_out(edition.id, edition.report),
        content=None if edition.draft is None else _content_out(edition.draft),
        materials=[_material_out(material) for material in edition.materials],
        stats=None if edition.stats is None else _stats_out(edition.stats),
        progress=None if progress is None else _progress_out(progress),
        revisions=[_brief_out(brief) for brief in revisions],
    )


_REFUSALS = {"invalid": 422, "no_data": 409, "limit": 429}


def _refused(exc: RequestRefused) -> HTTPException:
    return HTTPException(status_code=_REFUSALS.get(exc.reason, 400), detail=str(exc))


# ---------------------------------------------------------------- 接口

router = APIRouter(prefix="/api/v1", tags=["解读"])


@router.get("/editorial", summary="解读功能的现状：用的哪个模型、有哪些范围可选、今天是哪一期")
async def get_editorial(c: ContainerDep) -> EditorialOut:
    now = c.clock.now()
    return EditorialOut(
        model=c.model.name or None,
        timezone=str(c.editorial_tz),
        today=_period_out(Period.containing(EditionKind.DAILY, now, c.editorial_tz)),
        this_week=_period_out(Period.containing(EditionKind.WEEKLY, now, c.editorial_tz)),
        scopes=[_scope_out(info) for info in await c.stories.scopes()],
    )


@router.get("/editions/shelf", summary="报架：某个范围最近的各期，哪些有数据、哪些已有解读")
async def get_shelf(
    c: ContainerDep,
    scope: Annotated[str, Query(description="范围：all、category:tech、source:weibo")] = "all",
) -> ShelfOut:
    try:
        shelf = await c.browse_shelf.execute(scope)
    except RequestRefused as exc:
        raise _refused(exc) from exc
    return ShelfOut(
        scope=_scope_out(shelf.scope),
        daily=[_slot_out(slot) for slot in shelf.daily],
        weekly=[_slot_out(slot) for slot in shelf.weekly],
    )


@router.get("/editions", summary="最近发表的解读")
async def list_editions(
    c: ContainerDep, limit: Annotated[int, Query(ge=1, le=50)] = 12
) -> list[EditionBriefOut]:
    return [_brief_out(brief) for brief in await c.editions.recent(limit)]


@router.post(
    "/editions",
    status_code=202,
    summary="生成一版解读。立刻返回，生成在后台进行；同一期已在生成时返回那一版",
)
async def request_edition(body: EditionRequestIn, c: ContainerDep, request: Request) -> EditionOut:
    try:
        edition = await c.request_edition.execute(
            scope_key=body.scope, kind=body.kind, period_key=body.period
        )
    except RequestRefused as exc:
        raise _refused(exc) from exc
    loop = getattr(request.app.state, "edition_loop", None)
    if loop is not None:
        loop.wake()  # 本进程里有执行器就马上开始，不等轮询
    return await _edition_out(c, edition)


# 路由按声明的先后匹配。下面三条和「/editions/{kind}/{period}」一样都是两段，
# 必须写在它前面：否则会被当成 kind=<id>、period=events，得到一个 422。
_FOREVER = "private, max-age=31536000, immutable"  # 发表之后不再改，浏览器可以一直留着


@router.get(
    "/editions/{edition_id}/report.pdf",
    summary="这一版排好的 PDF 报告。默认在浏览器里打开，加 download=1 存成文件",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: {"description": "没有这份报告"}},
)
async def edition_report(
    edition_id: UUID,
    c: ContainerDep,
    download: Annotated[bool, Query(description="存成文件，而不是在浏览器里打开")] = False,
) -> Response:
    report = await c.editions.report(edition_id)
    if report is None:
        raise HTTPException(status_code=404, detail="这一版没有排好的报告")
    name = file_name(report.scope_label, report.kind, report.period_key, report.revision)
    # 文件名里有中文：filename* 给认得它的浏览器，filename 给其余的
    plain = f"BuzzHive-{report.kind.value}-{report.period_key}-v{report.revision}.pdf"
    disposition = "attachment" if download else "inline"
    return Response(
        content=report.pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"{disposition}; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"
            ),
            "Cache-Control": _FOREVER,
        },
    )


@router.get(
    "/editions/{edition_id}/cover.png",
    summary="报告第一页的预览图",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}, 404: {"description": "没有这份报告"}},
)
async def edition_cover(edition_id: UUID, c: ContainerDep) -> Response:
    cover = await c.editions.cover(edition_id)
    if cover is None:
        raise HTTPException(status_code=404, detail="这一版没有排好的报告")
    return Response(content=cover, media_type="image/png", headers={"Cache-Control": _FOREVER})


@router.get(
    "/editions/{edition_id}/events",
    summary="生成进度（SSE）。每条 progress 消息是一个 ProgressOut；结束时发一条 done",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def edition_events(edition_id: UUID, c: ContainerDep, request: Request) -> StreamingResponse:
    if await c.editions.progress(edition_id) is None:
        raise HTTPException(status_code=404, detail="没有这一版解读")

    async def stream() -> AsyncGenerator[str]:
        # 进度写在这一版自己的行上，这里定时读，有变化才推。
        # 所以执行器在哪个进程里都一样；断线重连就是重新读这一行，不需要补发。
        last_seq = -1
        quiet = 0.0
        while not await request.is_disconnected():
            snapshot = await c.editions.progress(edition_id)
            if snapshot is None:
                break
            changed = snapshot.seq != last_seq
            done = snapshot.status in ("published", "failed")
            if changed or done:
                last_seq = snapshot.seq
                quiet = 0.0
                payload = _progress_out(snapshot).model_dump_json()
                yield f"event: progress\ndata: {payload}\n\n"
            if done:
                yield f"event: done\ndata: {json.dumps({'status': snapshot.status})}\n\n"
                break
            await asyncio.sleep(SSE_INTERVAL)
            quiet += SSE_INTERVAL
            if quiet >= SSE_HEARTBEAT:
                quiet = 0.0
                yield ": keep-alive\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/editions/{kind}/{period}",
    summary="某一期的解读。默认取最新的一版；这一期还没有生成过时返回 404",
)
async def get_edition_of(
    kind: EditionKind,
    period: str,
    c: ContainerDep,
    scope: Annotated[str, Query(description="范围：all、category:tech、source:weibo")] = "all",
    revision: Annotated[int | None, Query(ge=1, description="第几版；不给即最新")] = None,
) -> EditionOut:
    try:
        info = await resolve_scope(c.stories, scope)
        resolved = resolve_period(kind, period, c.editorial_tz)
    except RequestRefused as exc:
        raise _refused(exc) from exc
    edition = await c.editions.find(info.scope.key, kind, resolved.key, revision)
    if edition is None:
        raise HTTPException(status_code=404, detail="这一期还没有生成过解读")
    return await _edition_out(c, edition)


@router.get("/editions/{edition_id}", summary="按 ID 取一版解读")
async def get_edition(edition_id: UUID, c: ContainerDep) -> EditionOut:
    edition = await c.editions.get(edition_id)
    if edition is None:
        raise HTTPException(status_code=404, detail="没有这一版解读")
    return await _edition_out(c, edition)
