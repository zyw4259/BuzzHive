"""工作进程：调度到期的 Feed 并执行抓取，运行发件箱中继与刊期执行器。

调度采用「到期表 + 定时 tick」：每个 tick 从数据库领取 next_run_at 已到的 Feed。
抓取周期因此是数据而不是代码，进程重启后也会自然补上停机期间到期的任务。
"""

import asyncio
import contextlib
import logging
import signal
from collections import defaultdict

from buzzhive.entrypoints.bootstrap import Container
from buzzhive.entrypoints.edition_loop import EditionLoop
from buzzhive.ingestion.application.ports import ClaimedFeed

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, container: Container) -> None:
        self._settings = container.settings
        self._feeds = container.feeds
        self._relay = container.relay
        self._stop = asyncio.Event()
        self._running: set[asyncio.Task[None]] = set()
        # 舱壁：每个数据源同时最多跑若干个抓取，一个源变慢不会占满全部并发名额。
        limit = container.settings.per_source_concurrency
        self._source_slots: defaultdict[str, asyncio.Semaphore] = defaultdict(
            lambda: asyncio.Semaphore(limit)
        )
        self._editions = EditionLoop(
            container.editorial, limit=self._settings.editorial_concurrency
        )

    def stop(self) -> None:
        self._stop.set()
        self._relay.wake()
        self._editions.stop()

    async def run(self) -> None:
        result = await self._feeds.sync.execute()
        log.info(
            "目录已同步：数据源 %d 个，新增 Feed %d 个，更新 %d 个，下线 %d 个",
            result.sources,
            result.feeds_created,
            result.feeds_updated,
            result.feeds_retired,
        )
        async with asyncio.TaskGroup() as group:
            group.create_task(self._scheduler_loop(group))
            group.create_task(self._relay_loop())
            group.create_task(self._editions.run())
        # 停止领取后仍可能有抓取刚刚提交。TaskGroup 等它们退出，再投递最后一批。
        await self._drain()

    async def _scheduler_loop(self, group: asyncio.TaskGroup) -> None:
        settings = self._settings
        while not self._stop.is_set():
            try:
                free = settings.fetch_concurrency - len(self._running)
                for claimed in await self._feeds.claim.execute(limit=free):
                    task = group.create_task(self._fetch(claimed), name=f"fetch:{claimed.slug}")
                    self._running.add(task)
                    task.add_done_callback(self._running.discard)
            except Exception:
                # 数据库短暂不可用等情况：记录后等下一个 tick，不让调度循环退出。
                log.exception("调度 tick 失败")
            await self._sleep(settings.scheduler_tick_seconds)

    async def _fetch(self, claimed: ClaimedFeed) -> None:
        async with self._source_slots[claimed.source_slug]:
            try:
                await self._feeds.fetch.execute(claimed.id)
            except Exception:
                log.exception("抓取 %s 时出现未预料的错误", claimed.slug)
            finally:
                self._relay.wake()

    async def _drain(self) -> None:
        try:
            await self._relay.drain()
        except Exception:
            log.exception("发件箱中继失败，未投递的事件将在下次重试")

    async def _relay_loop(self) -> None:
        poll = self._settings.outbox_poll_seconds
        while not self._stop.is_set():
            await self._drain()
            if not self._stop.is_set():
                await self._relay.wait(poll)

    async def _sleep(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stop.wait(), seconds)


async def run_worker(container: Container) -> None:
    worker = Worker(container)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop)
    log.info("工作进程启动，按 Ctrl+C 退出")
    try:
        await worker.run()
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)
        log.info("工作进程已停止")
