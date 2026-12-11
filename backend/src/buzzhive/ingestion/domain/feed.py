"""Feed 聚合根，以及数据源目录的定义。"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from buzzhive.ingestion.domain.breaker import (
    DEFAULT_BREAKER_POLICY,
    BreakerPolicy,
    BreakerState,
    CircuitBreaker,
)
from buzzhive.ingestion.domain.schedule import DEFAULT_SCHEDULE_POLICY, SchedulePolicy
from buzzhive.shared.types import FeedKind, ItemType

MAX_ERROR_LENGTH = 500

# ---------------------------------------------------------------- 目录定义


@dataclass(frozen=True, slots=True)
class FeedDef:
    """目录中的一个 Feed：静态定义，来自 catalog.yaml。"""

    slug: str
    name: str
    kind: FeedKind
    item_type: ItemType
    adapter: str  # 注册表中的适配器名
    interval: timedelta  # 基准抓取周期
    min_entries: int  # 少于这个条数视为解析漂移
    config: Mapping[str, Any] = field(default_factory=dict[str, Any])
    heat_label: str | None = None  # 热度数值的含义（热度、星标、播放…），只用于展示


@dataclass(frozen=True, slots=True)
class SourceDef:
    """目录中的一个数据源（平台）及其下属 Feed。"""

    slug: str
    name: str
    category: str  # tech / finance / general
    homepage: str
    feeds: tuple[FeedDef, ...]


# ---------------------------------------------------------------- 聚合根


@dataclass(slots=True)
class Feed:
    """一个可抓取的列表，连同它的调度状态与健康状态。

    「下次什么时候抓」完全由这里决定：成功、内容不变、失败、熔断，
    最终都体现为 next_run_at 的取值，调度器只需要比较这一个字段。
    """

    id: UUID
    source_id: UUID
    source_slug: str
    slug: str
    name: str
    kind: FeedKind
    item_type: ItemType
    adapter: str
    config: Mapping[str, Any]
    base_interval: timedelta
    current_interval: timedelta
    min_entries: int
    enabled: bool
    next_run_at: datetime
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    unchanged_streak: int = 0
    last_content_hash: str | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None

    def begin_attempt(self) -> None:
        self.breaker = self.breaker.begin_attempt()

    def record_success(
        self,
        now: datetime,
        digest: str,
        schedule: SchedulePolicy = DEFAULT_SCHEDULE_POLICY,
    ) -> bool:
        """记录一次成功的抓取，返回内容相对上次是否有变化。"""
        changed = digest != self.last_content_hash
        if changed:
            self.unchanged_streak = 0
            self.current_interval = schedule.after_changed(self.base_interval)
        else:
            self.unchanged_streak += 1
            self.current_interval = schedule.after_unchanged(
                self.base_interval, self.current_interval
            )

        self.breaker = self.breaker.on_success()
        self.last_content_hash = digest
        self.last_attempt_at = now
        self.last_success_at = now
        self.last_error = None
        self.next_run_at = now + self.current_interval
        return changed

    def record_failure(
        self,
        now: datetime,
        error: str,
        schedule: SchedulePolicy = DEFAULT_SCHEDULE_POLICY,
        breaker_policy: BreakerPolicy = DEFAULT_BREAKER_POLICY,
    ) -> bool:
        """记录一次失败的抓取，返回熔断器是否在这一次由闭合转为打开。

        探测失败（HALF_OPEN 回到 OPEN）不算「刚打开」，避免每次探测失败都重复告警。
        """
        was_closed = self.breaker.state is BreakerState.CLOSED
        self.breaker = self.breaker.on_failure(now, breaker_policy)
        self.last_attempt_at = now
        self.last_error = error[:MAX_ERROR_LENGTH]

        if self.breaker.retry_at is not None:
            self.next_run_at = self.breaker.retry_at
        else:
            self.next_run_at = now + schedule.after_failure(
                self.base_interval, self.breaker.consecutive_failures
            )
        return was_closed and self.breaker.is_open


# ---------------------------------------------------------------- 抓取记录


class FetchOutcome(StrEnum):
    CHANGED = "changed"  # 成功，内容有变化
    UNCHANGED = "unchanged"  # 成功，内容与上次相同
    FAILED = "failed"  # 数据源不可用或拒绝访问
    DRIFT = "drift"  # 解析漂移


@dataclass(frozen=True, slots=True)
class FetchRun:
    """一次抓取的审计记录。"""

    id: UUID
    feed_id: UUID
    started_at: datetime
    finished_at: datetime
    outcome: FetchOutcome
    entry_count: int
    duration_ms: int
    content_hash: str | None = None
    error: str | None = None
