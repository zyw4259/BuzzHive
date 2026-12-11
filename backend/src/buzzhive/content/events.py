"""内容上下文对外发布的领域事件。"""

from datetime import datetime
from typing import ClassVar
from uuid import UUID

from buzzhive.shared.events import DomainEvent


class ItemsIngested(DomainEvent):
    """一批条目首次入库。后续的事件聚合、热度评分从这里接续。"""

    event_type: ClassVar[str] = "content.items_ingested"

    feed_id: UUID
    feed_slug: str
    captured_at: datetime
    item_ids: list[UUID]
