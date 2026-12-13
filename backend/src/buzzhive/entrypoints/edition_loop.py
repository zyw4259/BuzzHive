"""刊期执行器：领取排队中的解读并生成（设计文档 6.5 节「生成是一个后台任务」）。

它是一个可以挂在任何进程里的循环：worker 进程里运行一个；接口进程里默认也运行一个，
因为演示时常常只开接口进程。两处同时运行不会重复，领取用 SKIP LOCKED 加租期。
"""

import asyncio
import contextlib
import logging

from buzzhive.entrypoints.bootstrap import Container

log = logging.getLogger(__name__)


class EditionLoop:
    def __init__(self, container: Container, *, poll_seconds: float = 2.0) -> None:
        self._c = container
        self._poll = poll_seconds
        self._limit = container.settings.editorial_concurrency
        self._stop = asyncio.Event()
        self._wakeup = asyncio.Event()
        self._running: set[asyncio.Task[None]] = set()

    def wake(self) -> None:
        """提示「有新任务了」，免得等到下一次轮询。"""
        self._wakeup.set()

    def stop(self) -> None:
        self._stop.set()
        self._wakeup.set()

    async def run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    await self._claim()
                except Exception:
                    # 数据库短暂不可用等情况：记录后等下一轮，不让循环退出
                    log.exception("领取解读任务失败")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wakeup.wait(), self._poll)
                self._wakeup.clear()
        finally:
            await self._abandon()

    async def _claim(self) -> None:
        while len(self._running) < self._limit:
            edition = await self._c.claim_edition.execute()
            if edition is None:
                return
            task = asyncio.create_task(
                self._c.run_edition.execute(edition), name=f"edition:{edition.id}"
            )
            self._running.add(task)
            task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        self._wakeup.set()  # 空出了名额，马上看看还有没有排队的

    async def _abandon(self) -> None:
        """进程要退出了：正在生成的不等它写完。用例会把它放回队列，由别的执行器接手。"""
        for task in list(self._running):
            task.cancel()
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)
