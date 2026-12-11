"""领域事件基类。

事件是限界上下文之间唯一的协作方式，属于「已发布语言」：
各上下文的 `events.py` 定义自己发布的事件，其他上下文只允许导入这些定义。
"""

from datetime import datetime
from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from buzzhive.shared.ids import new_id


class DomainEvent(BaseModel):
    """所有领域事件的基类。事件不可变，可无损序列化为 JSON。"""

    model_config = ConfigDict(frozen=True)

    event_type: ClassVar[str]
    """事件类型名，写入发件箱，用于反序列化时查找对应的类。"""

    event_id: UUID = Field(default_factory=new_id)
    occurred_at: datetime
