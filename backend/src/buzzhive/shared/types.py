"""共享内核：多个限界上下文共用的基础枚举。"""

from enum import StrEnum


class FeedKind(StrEnum):
    """订阅源的两种形态。"""

    RANKING = "ranking"  # 榜单型：条目有位次，如微博热搜
    STREAM = "stream"  # 流型：条目按时间排列，如财经快讯


class ItemType(StrEnum):
    """条目类型。"""

    HOT_TOPIC = "hot_topic"  # 热搜词
    ARTICLE = "article"
    FLASH = "flash"  # 快讯
    REPO = "repo"  # 代码仓库
    POST = "post"  # 社区帖子
    VIDEO = "video"
