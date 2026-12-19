"""发件箱事件的公共字段。各模块的 events.py 定义具体的消息格式。"""

from datetime import datetime
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from buzzhive.shared.ids import new_id


class DomainEvent(BaseModel):
    """所有领域事件的基类。事件不可变，可无损序列化为 JSON。"""

    model_config = ConfigDict(frozen=True)

    event_type: ClassVar[str]
    """持久化的事件类型名。中继按此名称选择处理器。"""

    event_id: UUID = Field(default_factory=new_id)
    occurred_at: datetime
