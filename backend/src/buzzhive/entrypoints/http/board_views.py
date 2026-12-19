"""榜单及时间线的 HTTP 表示。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from buzzhive.content.application.list_stories import Story, StoryList
from buzzhive.content.application.ports import BoardView


class FeedRefOut(BaseModel):
    slug: str
    name: str
    kind: str
    item_type: str
    category: str
    source_slug: str
    source_name: str
    source_homepage: str
    heat_label: str | None


class BoardEntryOut(BaseModel):
    item_id: UUID
    rank: int | None
    previous_rank: int | None
    title: str
    url: str
    heat: float | None
    excerpt: str | None
    author: str | None
    published_at: datetime | None
    first_seen_at: datetime
    best_rank: int | None
    extra: dict[str, Any]
    hours: float | None = None


class BoardOut(BaseModel):
    feed: FeedRefOut
    captured_at: datetime | None
    previous_captured_at: datetime | None
    next_captured_at: datetime | None
    entries: list[BoardEntryOut]


class WallOut(BaseModel):
    at: datetime  # 这面墙对应的时刻：回看时是请求的时刻，否则是服务器当前时间
    boards: list[BoardOut]


class StoryMemberOut(BaseModel):
    feed_slug: str  # 详细信息见 StoriesOut.feeds
    item_id: UUID
    rank: int | None
    previous_rank: int | None
    title: str
    url: str
    heat: float | None  # 平台自己的热度数值
    published_at: datetime | None
    first_seen_at: datetime
    extra: dict[str, Any]
    score: float  # 这一条的位次分


class StoryOut(BaseModel):
    id: UUID  # 成员里最早入库的条目的 ID；同一件事在相邻时刻通常不变
    heat: int  # 跨平台热度，0 到 100
    score: float  # 实时位次分或滚动综合分
    hours: float | None = None
    peak_heat: int | None = None
    sources: int  # 出现在几个不同的数据源
    first_seen_at: datetime
    members: list[StoryMemberOut]  # 按位次分从高到低


class StoriesOut(BaseModel):
    at: datetime
    category: str | None
    total: int  # 全部领域合计的事件数
    multi_source: int  # 所选领域跨平台事件数，分页前统计
    counts: dict[str, int]  # 各领域的事件数
    feeds: list[FeedRefOut]  # 参与合并的 Feed
    stories: list[StoryOut]  # 按热度从高到低


class TimelineBucketOut(BaseModel):
    at: datetime
    feeds: int  # 有变化的榜单数
    changes: int  # 变化次数
    new_items: int  # 新上榜的条目数


class TimelineOut(BaseModel):
    since: datetime
    until: datetime
    bucket_seconds: int
    buckets: list[TimelineBucketOut]  # 只含有变化的桶


class SearchHitOut(BaseModel):
    item_id: UUID
    title: str
    url: str
    excerpt: str | None
    feed_slug: str
    feed_name: str
    source_name: str
    category: str
    first_seen_at: datetime
    last_seen_at: datetime
    best_rank: int | None


def board_out(view: BoardView) -> BoardOut:
    return BoardOut(
        feed=FeedRefOut.model_validate(view.feed, from_attributes=True),
        captured_at=view.captured_at,
        previous_captured_at=view.previous_captured_at,
        next_captured_at=view.next_captured_at,
        entries=[BoardEntryOut.model_validate(e, from_attributes=True) for e in view.entries],
    )


def _story_out(story: Story) -> StoryOut:
    return StoryOut(
        id=story.id,
        heat=story.heat,
        score=story.score,
        hours=story.hours,
        peak_heat=story.peak_heat,
        sources=story.sources,
        first_seen_at=story.first_seen_at,
        members=[
            StoryMemberOut(
                feed_slug=member.feed.slug,
                item_id=member.entry.item_id,
                rank=member.entry.rank,
                previous_rank=member.entry.previous_rank,
                title=member.entry.title,
                url=member.entry.url,
                heat=member.entry.heat,
                published_at=member.entry.published_at,
                first_seen_at=member.entry.first_seen_at,
                extra=member.entry.extra,
                score=member.score,
            )
            for member in story.members
        ],
    )


def stories_out(result: StoryList, at: datetime, limit: int | None, newest: bool) -> StoriesOut:
    stories = result.stories
    if newest:
        stories = sorted(stories, key=lambda s: s.first_seen_at, reverse=True)
    return StoriesOut(
        at=at,
        category=result.category,
        total=result.total,
        multi_source=sum(s.sources > 1 for s in stories),
        counts=result.counts,
        feeds=[FeedRefOut.model_validate(feed, from_attributes=True) for feed in result.feeds],
        stories=[_story_out(story) for story in stories[:limit]],
    )
