"""内容上下文的门面：别的上下文要同步查询内容时，只允许导入这个模块。

事件定义（events.py）是内容上下文「说出去的话」，这里是它「答得上的问题」。
门面只转出查询用例和它们的结果类型；内容上下文的领域规则、表结构都不经过这里外泄，
所以聚合规则怎么改、快照表怎么存，调用方都不受影响。见设计文档 4.4 节规则 3。
"""

from buzzhive.content.application.ports import FeedInfo, WindowEntry, WindowQuery
from buzzhive.content.application.window_stories import (
    ListWindowStories,
    WindowDigest,
    WindowMember,
    WindowStory,
)

__all__ = [
    "FeedInfo",
    "ListWindowStories",
    "WindowDigest",
    "WindowEntry",
    "WindowMember",
    "WindowQuery",
    "WindowStory",
]
