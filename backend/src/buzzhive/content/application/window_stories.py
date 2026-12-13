"""滚动热榜和刊期选稿：全量聚类，按实际位次轨迹评分。"""

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from buzzhive.content.application.ports import FeedInfo, WindowEntry, WindowQuery
from buzzhive.content.domain.stories import (
    STREAM_WEIGHT,
    Fingerprint,
    cluster,
    heat,
    position_score,
)
from buzzhive.content.domain.window import Signal, score_days, window_score
from buzzhive.shared.types import FeedKind


@dataclass(frozen=True, slots=True)
class WindowMember:
    """事件在某个榜单上的一条。"""

    entry: WindowEntry
    score: float  # 位次分，按窗口内的最高位次
    hours: float  # 窗口内在榜的小时数；快讯记为 0


@dataclass(frozen=True, slots=True)
class WindowStory:
    id: UUID  # 成员里最早入库的条目的 ID
    score: float  # 同一时刻的跨平台位次信号峰值
    heat: int  # 0 到 100，窗口内的最高热度
    window_score: float  # W
    sources: int  # 出现在几个不同的数据源
    hours: float  # 在榜区间并集的小时数
    daily_peaks: tuple[tuple[datetime, int], ...]  # 有观测的各天及峰值热度
    first_seen_at: datetime
    last_seen_at: datetime
    members: list[WindowMember]  # 按位次分从高到低


@dataclass(frozen=True, slots=True)
class WindowDigest:
    start: datetime
    end: datetime
    feeds: list[FeedInfo]  # 范围内的 Feed
    snapshots: int  # 窗口内的榜单快照份数
    entries: int  # 窗口内出现过的条目数
    stories: list[WindowStory]  # 按窗口得分从高到低；同分快讯轮流取各时段


class ListWindowStories:
    def __init__(self, windows: WindowQuery) -> None:
        self._windows = windows

    async def execute(
        self,
        *,
        start: datetime,
        end: datetime,
        category: str | None = None,
        source: str | None = None,
        day_bounds: tuple[datetime, ...] = (),
        feed_slug: str | None = None,
    ) -> WindowDigest:
        # 刊期边界包含最后一天的终点；未定稿只截取材截止时间，不改变分母或榜单范围。
        if not day_bounds:
            count = 7 if end - start > timedelta(days=1) else 1
            day_bounds = tuple(start + timedelta(days=i) for i in range(count + 1))
        scan = await self._windows.scan(
            start=start,
            end=end,
            category=category,
            source=source,
            cadence="weekly" if len(day_bounds) > 2 else "daily",
            feed_slug=feed_slug,
        )
        stories = await asyncio.to_thread(_aggregate, scan.entries, day_bounds)
        return WindowDigest(
            start=start,
            end=end,
            feeds=scan.feeds,
            snapshots=scan.snapshots,
            entries=len(scan.entries),
            stories=stories,
        )


def _aggregate(entries: list[WindowEntry], bounds: tuple[datetime, ...]) -> list[WindowStory]:
    # 弱信号在多个平台上合起来可能很强，不能按单条分数提前截断。
    members = sorted(map(_member, entries), key=lambda m: (-m.score, -m.hours, m.entry.item_id))
    groups = cluster(
        [
            (
                m.entry.item_id,
                Fingerprint.of(
                    source=m.entry.feed.source_slug,
                    title=m.entry.title,
                    canonical_url=m.entry.canonical_url,
                ),
            )
            for m in members
        ]
    )
    return rank_groups([[members[i] for i in group] for group in groups], bounds)


def rank_groups(
    groups: list[list[WindowMember]], bounds: tuple[datetime, ...]
) -> list[WindowStory]:
    stories = [_story(group, bounds) for group in groups if group]
    stories.sort(key=lambda s: (-s.window_score, -s.first_seen_at.timestamp(), s.id))
    # 没有位次、也没有重要标记的单源快讯常常整批同分。按时段轮取，不虚构热度。
    counts: Counter[tuple[float, str, datetime]] = Counter()

    def stream_round(story: WindowStory) -> tuple[float, int]:
        lead = story.members[0].entry
        if lead.feed.kind != FeedKind.STREAM:
            return -story.window_score, 0
        bucket = (
            story.daily_peaks[0][0]
            if len(bounds) > 2
            else story.first_seen_at.replace(minute=0, second=0, microsecond=0)
        )
        key = (story.window_score, lead.feed.source_slug, bucket)
        counts[key] += 1
        return -story.window_score, counts[key] - 1

    stories.sort(key=stream_round)
    return stories


def _member(entry: WindowEntry) -> WindowMember:
    if entry.feed.kind == FeedKind.RANKING:
        return WindowMember(
            entry=entry, score=position_score(entry.best_rank), hours=entry.present_seconds / 3600
        )
    score = position_score(
        None, important=entry.extra.get("important") is True, weight=STREAM_WEIGHT
    )
    return WindowMember(entry=entry, score=score, hours=0.0)


def _story(members: list[WindowMember], bounds: tuple[datetime, ...]) -> WindowStory:
    signals: list[Signal] = []
    for member in members:
        entry = member.entry
        source = entry.feed.source_slug
        if entry.feed.kind == FeedKind.RANKING:
            signals.extend(
                Signal(source, s.start, s.end, position_score(s.rank)) for s in entry.spans
            )
        else:
            signals.append(Signal(source, entry.seen_from, entry.seen_from, member.score))
    days = score_days(signals, bounds)
    score = max(day.peak for day in days)
    return WindowStory(
        id=min(member.entry.item_id for member in members),
        score=score,
        heat=heat(score),
        window_score=window_score(days),
        sources=len({member.entry.feed.source_slug for member in members}),
        hours=sum(day.hours for day in days),
        daily_peaks=tuple((day.start, heat(day.peak)) for day in days),
        first_seen_at=min(member.entry.seen_from for member in members),
        last_seen_at=max(member.entry.seen_to for member in members),
        members=members,
    )
