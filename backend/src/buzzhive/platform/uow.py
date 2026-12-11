"""工作单元的 SQL 实现基类。

一个工作单元 = 一条数据库连接上的一个事务。各上下文的工作单元继承它，
再挂上自己的仓储。`commit()` 时把累积的领域事件写进发件箱，与业务数据同事务。
"""

from types import TracebackType
from typing import Self
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from buzzhive.platform.outbox import outbox_events, processed_events
from buzzhive.shared.events import DomainEvent


class SqlUnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._conn: AsyncConnection | None = None
        self._tx: AsyncTransaction | None = None
        self._events: list[DomainEvent] = []

    async def __aenter__(self) -> Self:
        self._conn = await self._engine.connect()
        self._tx = await self._conn.begin()
        self._events = []
        self._bind(self._conn)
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

    async def claim_event(self, consumer: str, event_id: UUID) -> bool:
        """幂等消费：登记「consumer 处理过 event_id」。

        返回 False 表示之前已经处理过，调用方应当直接返回。
        登记与业务写入在同一个事务里，所以要么都生效要么都不生效。
        """
        # 用 RETURNING 判断这一行是不是本次插入的。不用 rowcount：
        # 驱动对 INSERT 语句不保证给出可靠的 rowcount。
        inserted = await self.conn.execute(
            pg_insert(processed_events)
            .values(consumer=consumer, event_id=event_id)
            .on_conflict_do_nothing()
            .returning(processed_events.c.event_id)
        )
        return inserted.first() is not None

    async def commit(self) -> None:
        if self._tx is None:
            raise RuntimeError("工作单元尚未进入（缺少 async with）")
        if self._events:
            await self.conn.execute(
                insert(outbox_events),
                [
                    {
                        "id": event.event_id,
                        "event_type": event.event_type,
                        "payload": event.model_dump(mode="json"),
                        "occurred_at": event.occurred_at,
                        # 与中继使用同一个时钟（应用时钟），不混用数据库的 now()
                        "next_attempt_at": event.occurred_at,
                    }
                    for event in self._events
                ],
            )
            self._events = []
        await self._tx.commit()
