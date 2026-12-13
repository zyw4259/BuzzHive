"""用例：一段时间窗口内的事件，按窗口得分排序（设计文档 6.5 节「聚合与评分」）。

与主榜（list_stories）用同一套聚合规则与位次信号，区别在于：
主榜看的是某一时刻的榜单，这里看的是一段时间，位次取窗口内的最高位次，
再乘上在榜时长的对数。日报、周报从这里取材。
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from buzzhive.content.application.ports import FeedInfo, WindowEntry, WindowQuery
from buzzhive.content.domain.stories import (
    STREAM_WEIGHT,
    Fingerprint,
    cluster,
    fused_score,
    heat,
    position_score,
    window_score,
)
from buzzhive.shared.types import FeedKind

# 参与聚合的条目上限。一周的窗口可能有两三万个条目，聚合的开销随条目数增长很快；
# 排在后面的条目进不了选稿，先按条目自身的窗口得分截断。
ENTRY_LIMIT = 4000


@dataclass(frozen=True, slots=True)
class WindowMember:
    """事件在某个榜单上的一条。"""

    entry: WindowEntry
    score: float  # 位次分，按窗口内的最高位次
    hours: float  # 窗口内在榜的小时数；快讯记为 0


@dataclass(frozen=True, slots=True)
class WindowStory:
    id: UUID  # 成员里最早入库的条目的 ID
    score: float  # 窗口内的位次信号 R*
    heat: int  # 0 到 100，窗口内的最高热度（上界估计）
    window_score: float  # W
    sources: int  # 出现在几个不同的数据源
    hours: float  # 在榜小时数，取各成员里最长的
    first_seen_at: datetime
    last_seen_at: datetime
    members: list[WindowMember]  # 按位次分从高到低


@dataclass(frozen=True, slots=True)
class WindowDigest:
    start: datetime
    end: datetime
    feeds: list[FeedInfo]  # 范围内的 Feed
    snapshots: int  # 窗口内的榜单快照份数
    entries: int  # 窗口内出现过的条目数（截断之前）
    stories: list[WindowStory]  # 按窗口得分从高到低；同分时较新的在前


class ListWindowStories:
    def __init__(self, windows: WindowQuery, *, entry_limit: int = ENTRY_LIMIT) -> None:
        self._windows = windows
        self._entry_limit = entry_limit

    async def execute(
        self,
        *,
        start: datetime,
        end: datetime,
        category: str | None = None,
        source: str | None = None,
    ) -> WindowDigest:
        scan = await self._windows.scan(start=start, end=end, category=category, source=source)
        members = [_member(entry) for entry in scan.entries]
        # 得分高的先处理，事件由它得分最高的条目建立；截断也按这个顺序
        members.sort(key=lambda member: -window_score(member.score, member.hours))
        members = members[: self._entry_limit]

        fingerprints = [
            (
                member.entry.item_id,
                Fingerprint.of(
                    source=member.entry.feed.source_slug,
                    title=member.entry.title,
                    canonical_url=member.entry.canonical_url,
                ),
            )
            for member in members
        ]
        # 聚合是纯计算，几千个条目要算上一两秒：放到线程里，不占住事件循环
        groups = await asyncio.to_thread(cluster, fingerprints)

        stories = [_story([members[index] for index in group]) for group in groups]
        stories.sort(key=lambda story: (-story.window_score, -story.first_seen_at.timestamp()))
        return WindowDigest(
            start=start,
            end=end,
            feeds=scan.feeds,
            snapshots=scan.snapshots,
            entries=len(scan.entries),
            stories=stories,
        )


def _member(entry: WindowEntry) -> WindowMember:
    if entry.feed.kind == FeedKind.RANKING:
        # 从第一次到最后一次在榜的跨度是上限；条目中途离过榜的，按逐段累计的时长算。
        seconds = max((entry.seen_to - entry.seen_from).total_seconds(), 0.0)
        if entry.present_seconds is not None:
            seconds = min(seconds, max(entry.present_seconds, 0.0))
        return WindowMember(
            entry=entry, score=position_score(entry.best_rank), hours=seconds / 3600
        )
    score = position_score(
        None, important=entry.extra.get("important") is True, weight=STREAM_WEIGHT
    )
    return WindowMember(entry=entry, score=score, hours=0.0)


def _story(members: list[WindowMember]) -> WindowStory:
    ranked = sorted(members, key=lambda member: -member.score)
    score = fused_score((member.entry.feed.source_slug, member.score) for member in ranked)
    hours = max(member.hours for member in ranked)
    return WindowStory(
        id=min(member.entry.item_id for member in ranked),
        score=score,
        heat=heat(score),
        window_score=window_score(score, hours),
        sources=len({member.entry.feed.source_slug for member in ranked}),
        hours=hours,
        first_seen_at=min(member.entry.seen_from for member in ranked),
        last_seen_at=max(member.entry.seen_to for member in ranked),
        members=ranked,
    )
