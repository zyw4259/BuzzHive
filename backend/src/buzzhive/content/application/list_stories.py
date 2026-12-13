"""用例：把某一时刻的各个榜单合成一条主榜（设计文档 6.3、6.4 节）。

同一件事只出现一次，后面带着它在各个平台上的位置；按跨平台热度排序。

事件在查询时由当时的榜单现算，不落库。好处是任一时刻都能合并，时光机直接可用；
代价是事件没有持久的身份。这里取成员里最早入库的条目的 ID 作为事件 ID（条目 ID 是 UUIDv7，
越早越小），同一件事在相邻时刻、不同领域下通常不变，够界面用来做重排动画和记住展开状态。
需要持久事件的功能（事件详情、订阅推送）到时再加增量聚类，见设计文档 18.3 节。
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from buzzhive.content.application.ports import BoardEntry, BoardQuery, FeedInfo
from buzzhive.content.domain.stories import (
    STREAM_WEIGHT,
    Fingerprint,
    cluster,
    fused_score,
    heat,
    position_score,
)
from buzzhive.shared.types import FeedKind

# 每个榜单参与合并的条数：榜单型取前 20 名，流型取最新的 20 条。
WINDOW = 20


@dataclass(frozen=True, slots=True)
class StoryMember:
    """事件在某个榜单上的一条。"""

    feed: FeedInfo
    entry: BoardEntry
    score: float  # 这一条的位次分


@dataclass(frozen=True, slots=True)
class Story:
    id: UUID
    score: float  # 实时榜为位次信号，滚动榜为窗口综合得分
    heat: int  # 0 到 100
    sources: int  # 出现在几个不同的数据源
    first_seen_at: datetime  # 最早出现在任一榜单上的时刻
    members: list[StoryMember]  # 按位次分从高到低
    hours: float | None = None  # 仅滚动榜有在榜时长和峰值
    peak_heat: int | None = None


@dataclass(frozen=True, slots=True)
class StoryList:
    category: str | None  # 只看哪个领域；None 表示全部
    total: int  # 全部领域合计的事件数
    counts: dict[str, int]  # 各领域的事件数。跨领域的事件在每个领域各算一次
    feeds: list[FeedInfo]  # 参与合并的 Feed（已按领域筛过），按目录顺序
    stories: list[Story]  # 按热度从高到低；同分时较新的在前


class ListStories:
    def __init__(self, boards: BoardQuery) -> None:
        self._boards = boards

    async def execute(
        self, *, at: datetime | None = None, category: str | None = None
    ) -> StoryList | None:
        """at 为 None 表示现在。category 不是已有的领域时返回 None。"""
        views = await self._boards.wall(at=at, limit=WINDOW)
        categories = list(dict.fromkeys(view.feed.category for view in views))
        if category is not None and category not in categories:
            return None

        members = [
            StoryMember(feed=view.feed, entry=entry, score=_score(view.feed, entry))
            for view in views
            for entry in view.entries
        ]
        # 得分高的先处理，事件由它得分最高的条目建立。排序是稳定的：同分时保持目录顺序与位次
        members.sort(key=lambda member: -member.score)
        groups = [
            [members[i] for i in group]
            for group in cluster(
                [
                    (
                        member.entry.item_id,
                        Fingerprint.of(
                            source=member.feed.source_slug,
                            title=member.entry.title,
                            canonical_url=member.entry.canonical_url,
                        ),
                    )
                    for member in members
                ]
            )
        ]

        # 先在全部榜单上聚类，再按领域筛：跨领域的事件在每个领域里只算它在该领域的部分
        counts = {
            name: sum(1 for group in groups if any(m.feed.category == name for m in group))
            for name in categories
        }
        selected = (
            [[m for m in group if m.feed.category == category] for group in groups]
            if category is not None
            else groups
        )
        stories = [_story(group) for group in selected if group]
        stories.sort(key=lambda story: (-story.score, -story.first_seen_at.timestamp()))
        return StoryList(
            category=category,
            total=len(groups),
            counts=counts,
            feeds=[
                view.feed for view in views if category is None or view.feed.category == category
            ],
            stories=stories,
        )


def _score(feed: FeedInfo, entry: BoardEntry) -> float:
    if feed.kind == FeedKind.RANKING:
        return position_score(entry.rank)
    return position_score(
        None, important=entry.extra.get("important") is True, weight=STREAM_WEIGHT
    )


def _story(members: list[StoryMember]) -> Story:
    ranked = sorted(members, key=lambda member: -member.score)
    score = fused_score((member.feed.source_slug, member.score) for member in ranked)
    return Story(
        id=min(member.entry.item_id for member in ranked),
        score=score,
        heat=heat(score),
        sources=len({member.feed.source_slug for member in ranked}),
        first_seen_at=min(member.entry.first_seen_at for member in ranked),
        members=ranked,
    )
