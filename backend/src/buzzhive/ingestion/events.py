"""采集上下文对外发布的领域事件。其他上下文只允许导入本模块。"""

from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from buzzhive.shared.events import DomainEvent
from buzzhive.shared.types import FeedKind, ItemType


class FetchedEntry(BaseModel):
    """事件中携带的一条原始条目。"""

    model_config = ConfigDict(frozen=True)

    external_id: str
    title: str
    url: str
    rank: int | None = None
    heat: float | None = None
    excerpt: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    extra: dict[str, Any] = Field(default_factory=dict[str, Any])


class FeedFetched(DomainEvent):
    """一次抓取成功。

    事件自带完整条目（事件携带状态转移），订阅方不需要回头查询采集上下文。
    """

    event_type: ClassVar[str] = "ingestion.feed_fetched"

    run_id: UUID
    feed_id: UUID
    feed_slug: str
    source_id: UUID
    source_slug: str
    kind: FeedKind
    item_type: ItemType
    captured_at: datetime
    changed: bool  # 榜单成员或位次相对上次是否变化
    entries: list[FetchedEntry]


class FeedDegraded(DomainEvent):
    """某个 Feed 连续失败，熔断器由闭合转为打开。"""

    event_type: ClassVar[str] = "ingestion.feed_degraded"

    feed_id: UUID
    feed_slug: str
    error: str
    consecutive_failures: int
    retry_at: datetime | None
