"""事务性发件箱（Transactional Outbox）与幂等消费。

写入侧：用例提交时，领域事件与业务数据在同一个事务里写入 `outbox_events`，
        所以「数据写了但事件丢了」不可能发生。
投递侧：中继取出未投递的事件，逐个调用订阅方，全部成功后标记为已投递。
        中继可能重复投递（至少一次），订阅方用 `processed_events` 去重，
        两者合起来得到「恰好一次」的效果。
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast

from sqlalchemy import Column, DateTime, Index, Integer, Table, Text, Uuid, func, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine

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


type EventHandler = Callable[[Any], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Subscription:
    consumer: str
    handler: EventHandler


class EventBus:
    """事件类型与订阅方的登记表。组合根在启动时完成全部订阅。"""

    def __init__(self) -> None:
        self._types: dict[str, type[DomainEvent]] = {}
        self._subscriptions: dict[str, list[Subscription]] = {}

    def register(self, event_cls: type[DomainEvent]) -> None:
        """登记一个事件类型，使中继能够反序列化它（即使暂时没有订阅方）。"""
        self._types[event_cls.event_type] = event_cls

    def subscribe[E: DomainEvent](
        self,
        event_cls: type[E],
        consumer: str,
        handler: Callable[[E], Awaitable[None]],
    ) -> None:
        self.register(event_cls)
        self._subscriptions.setdefault(event_cls.event_type, []).append(
            Subscription(consumer=consumer, handler=cast(EventHandler, handler))
        )

    def decode(self, event_type: str, payload: dict[str, Any]) -> DomainEvent | None:
        event_cls = self._types.get(event_type)
        return None if event_cls is None else event_cls.model_validate(payload)

    def subscriptions(self, event_type: str) -> list[Subscription]:
        return self._subscriptions.get(event_type, [])


class OutboxRelay:
    """把发件箱里的事件投递给订阅方。"""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        bus: EventBus,
        clock: Clock,
        max_backoff: timedelta = timedelta(minutes=10),
    ) -> None:
        self._engine = engine
        self._bus = bus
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
        订阅方在各自独立的事务里执行。
        """
        async with self._engine.connect() as conn, conn.begin():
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
                event = self._bus.decode(row.event_type, row.payload)
                if event is not None:
                    for subscription in self._bus.subscriptions(row.event_type):
                        await subscription.handler(event)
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
