"""工作单元的 SQL 实现基类。

一个工作单元 = 一条数据库连接上的一个事务。各上下文的工作单元继承它，
再挂上自己的仓储。`commit()` 时把累积的领域事件写进发件箱，与业务数据同事务。
"""

from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from buzzhive.platform.outbox import enqueue
from buzzhive.shared.events import DomainEvent


class SqlUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._conn: AsyncConnection | None = None
        self._tx: AsyncTransaction | None = None
        self._events: list[DomainEvent] = []

    async def __aenter__(self) -> Self:
        self._conn = await self._engine.connect()
        try:
            self._tx = await self._conn.begin()
            self._events = []
            self._bind(self._conn)
        except BaseException:
            await self._conn.close()
            self._conn = None
            self._tx = None
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # 没有显式 commit 就退出（包括异常退出）一律回滚。
        try:
            if self._tx is not None and self._tx.is_active:
                await self._tx.rollback()
        finally:
            if self._conn is not None:
                await self._conn.close()
            self._conn = None
            self._tx = None

    def _bind(self, conn: AsyncConnection) -> None:
        """子类在这里用连接创建自己的仓储。"""

    @property
    def conn(self) -> AsyncConnection:
        if self._conn is None:
            raise RuntimeError("工作单元尚未进入（缺少 async with）")
        return self._conn

    def add_event(self, event: DomainEvent) -> None:
        self._events.append(event)

    async def commit(self) -> None:
        if self._tx is None:
            raise RuntimeError("工作单元尚未进入（缺少 async with）")
        await enqueue(self.conn, self._events)
        await self._tx.commit()
        self._events.clear()
