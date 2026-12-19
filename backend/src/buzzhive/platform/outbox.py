"""PostgreSQL 发件箱。处理本地事件、幂等登记和投递确认共用一个事务。"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Column,
    DateTime,
    Index,
    Integer,
    Table,
    Text,
    Uuid,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from buzzhive.platform.db import metadata
from buzzhive.shared.clock import Clock
from buzzhive.shared.events import DomainEvent

log = logging.getLogger(__name__)

outbox_events = Table(
    "outbox_events",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("event_type", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("dispatched_at", DateTime(timezone=True)),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False),
    Column("last_error", Text),
)
# 中继只扫未投递的事件，用部分索引保持这次扫描始终很小。
Index(
    "ix_outbox_events_pending",
    outbox_events.c.next_attempt_at,
    postgresql_where=outbox_events.c.dispatched_at.is_(None),
)

processed_events = Table(
    "processed_events",
    metadata,
    Column("consumer", Text, primary_key=True),
    Column("event_id", Uuid, primary_key=True),
    Column("processed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


async def enqueue(conn: AsyncConnection, events: Sequence[DomainEvent]) -> None:
    if not events:
        return
    await conn.execute(
        insert(outbox_events),
        [
            {
                "id": event.event_id,
                "event_type": event.event_type,
                "payload": event.model_dump(mode="json"),
                "occurred_at": event.occurred_at,
                "next_attempt_at": event.occurred_at,
            }
            for event in events
        ],
    )


@dataclass(frozen=True, slots=True)
class Subscription:
    consumer: str
    handler: Callable[[AsyncConnection, dict[str, Any]], Awaitable[DomainEvent | None]]

    async def deliver(self, conn: AsyncConnection, event_id: UUID, payload: dict[str, Any]) -> None:
        """在同一个保存点中完成去重登记、本地写入和后续事件登记。"""
        async with conn.begin_nested():
            claimed = await conn.execute(
                pg_insert(processed_events)
                .values(consumer=self.consumer, event_id=event_id)
                .on_conflict_do_nothing()
                .returning(processed_events.c.event_id)
            )
            if claimed.first() is None:
                return
            follow_up = await self.handler(conn, payload)
            if follow_up is not None:
                await enqueue(conn, [follow_up])


class OutboxRelay:
    """把发件箱里的事件投递给订阅方。"""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        routes: Mapping[str, Subscription | None],
        clock: Clock,
        max_backoff: timedelta = timedelta(minutes=10),
    ) -> None:
        self._engine = engine
        self._routes = dict(routes)
        self._clock = clock
        self._max_backoff = max_backoff
        self._wakeup = asyncio.Event()

    def wake(self) -> None:
        """提示中继「有新事件了」，免得等到下一次轮询。"""
        self._wakeup.set()

    async def wait(self, max_seconds: float) -> None:
        """等待被唤醒，最多等 max_seconds 秒（轮询兜底）。"""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wakeup.wait(), max_seconds)
        self._wakeup.clear()

    async def drain(self, max_events: int = 1000) -> int:
        """连续投递，直到没有待投递的事件为止。返回成功投递的数量。"""
        delivered = 0
        for _ in range(max_events):
            outcome = await self.dispatch_next()
            if outcome is None:
                break
            delivered += int(outcome)
        return delivered

    async def dispatch_next(self) -> bool | None:
        """投递一条事件。返回 None 表示没有待投递的事件；True/False 表示投递成功/失败。

        整个过程持有该事件行的行锁（SKIP LOCKED），因此多个中继并发时不会重复处理；
        订阅方只做本地数据库写入，失败时退回保存点，让重试记录可以正常提交。
        """
        async with self._engine.begin() as conn:
            now = self._clock.now()
            row = (
                await conn.execute(
                    select(
                        outbox_events.c.id,
                        outbox_events.c.event_type,
                        outbox_events.c.payload,
                        outbox_events.c.attempts,
                    )
                    .where(
                        outbox_events.c.dispatched_at.is_(None),
                        outbox_events.c.next_attempt_at <= now,
                    )
                    .order_by(outbox_events.c.next_attempt_at, outbox_events.c.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).first()
            if row is None:
                return None

            error: str | None = None
            try:
                # 显式登记为 None 的通知只留作记录。未知类型要重试，避免混合版本升级时丢事件。
                route = self._routes[row.event_type]
                if route is not None:
                    await route.deliver(conn, row.id, row.payload)
            except Exception as exc:
                log.exception("事件投递失败 type=%s id=%s", row.event_type, row.id)
                error = f"{type(exc).__name__}: {exc}"[:500]

            if error is None:
                await conn.execute(
                    update(outbox_events)
                    .where(outbox_events.c.id == row.id)
                    .values(dispatched_at=self._clock.now(), last_error=None)
                )
                return True

            attempts = row.attempts + 1
            backoff = min(timedelta(seconds=5 * 2 ** min(attempts, 10)), self._max_backoff)
            await conn.execute(
                update(outbox_events)
                .where(outbox_events.c.id == row.id)
                .values(
                    attempts=attempts,
                    next_attempt_at=self._clock.now() + backoff,
                    last_error=error,
                )
            )
            return False
