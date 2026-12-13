"""编辑上下文对外发布的领域事件。其他上下文只允许导入本模块。"""

from datetime import datetime
from typing import ClassVar
from uuid import UUID

from buzzhive.shared.events import DomainEvent


class EditionPublished(DomainEvent):
    """一版解读已发表。订阅上下文将来从这里接续，为「刊期一出就发」的订阅生成简报。"""

    event_type: ClassVar[str] = "editorial.edition_published"

    edition_id: UUID
    scope: str  # all、category:tech、source:weibo
    kind: str  # daily 或 weekly
    period_key: str
    revision: int
    headline: str
    final: bool  # 是否定稿
    published_at: datetime
