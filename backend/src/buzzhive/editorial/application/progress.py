"""解读进度、流式预览与生成任务续租。"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator, Callable
from datetime import timedelta
from typing import Any

from buzzhive.editorial.application.ports import Harvest, ProgressBoard
from buzzhive.editorial.domain.draft import Review, preview
from buzzhive.editorial.domain.edition import Edition, Manuscript, Report
from buzzhive.editorial.domain.errors import Superseded
from buzzhive.editorial.domain.material import Dossier

log = logging.getLogger(__name__)


class ProgressReporter:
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
