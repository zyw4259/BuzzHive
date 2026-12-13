"""以查询时刻为终点的滚动热榜。复用刊期评分，不套用报告的选稿配额。"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from buzzhive.content.application.list_stories import Story, StoryList, StoryMember
from buzzhive.content.application.ports import BoardEntry, BoardView, FeedInfo
from buzzhive.content.application.window_stories import (
    ListWindowStories,
    WindowDigest,
    WindowMember,
    WindowStory,
    rank_groups,
)
from buzzhive.content.domain.stories import heat
from buzzhive.shared.clock import Clock


def _bounds(end: datetime, hours: int) -> tuple[datetime, ...]:
    if hours == 168:
        return tuple(end - timedelta(days=i) for i in range(7, -1, -1))
    return end - timedelta(hours=hours), end


def _entry(member: WindowMember, rank: int | None) -> BoardEntry:
    e = member.entry
    return BoardEntry(
        item_id=e.item_id,
        rank=rank,
        previous_rank=None,
        title=e.title,
        url=e.url,
        canonical_url=e.canonical_url,
        heat=e.peak_heat,
        excerpt=e.excerpt,
        author=e.author,
        published_at=e.published_at,
        first_seen_at=e.seen_from,
        best_rank=e.best_rank,
        extra=e.extra,
        hours=member.hours,
    )


def _story(s: WindowStory) -> Story:
    return Story(
        id=s.id,
        score=s.window_score,
        heat=heat(s.window_score),
        sources=s.sources,
        first_seen_at=s.first_seen_at,
        hours=s.hours,
        peak_heat=s.heat,
        members=[
            StoryMember(m.entry.feed, _entry(m, m.entry.best_rank), m.score) for m in s.members
        ],
    )


@dataclass(frozen=True, slots=True)
class _Ranking:
    at: datetime
    feeds: list[FeedInfo]
    all: list[Story]
    categories: dict[str, list[Story]]


def _ranking(digest: WindowDigest, bounds: tuple[datetime, ...]) -> _Ranking:
    # 和实时榜一样，先全网聚合，再按领域剔除无关成员并重算分数。缓存里不保留位次轨迹。
    categories: dict[str, list[Story]] = {}
    for name in dict.fromkeys(f.category for f in digest.feeds):
        groups = [[m for m in s.members if m.entry.feed.category == name] for s in digest.stories]
        categories[name] = [_story(s) for s in rank_groups(groups, bounds)]
    return _Ranking(digest.end, digest.feeds, [_story(s) for s in digest.stories], categories)


class RollingBoards:
    def __init__(self, windows: ListWindowStories, clock: Clock) -> None:
        self._windows = windows
        self._clock = clock
        # 每种跨度只存最近一份。并发请求和切领域、翻页共用计算结果。
        self._cache: dict[int, _Ranking] = {}
        self._locks = {hours: asyncio.Lock() for hours in (6, 24, 168)}

    async def _load(self, hours: int) -> _Ranking:
        async with self._locks[hours]:
            now = self._clock.now()
            cached = self._cache.get(hours)
            if cached and timedelta(0) <= now - cached.at < timedelta(seconds=30):
                return cached
            bounds = _bounds(now, hours)
            digest = await self._windows.execute(start=bounds[0], end=now, day_bounds=bounds)
            ranking = await asyncio.to_thread(_ranking, digest, bounds)
            self._cache[hours] = ranking
            return ranking

    async def stories(self, hours: int, category: str | None) -> tuple[datetime, StoryList] | None:
        ranking = await self._load(hours)
        if category is not None and category not in ranking.categories:
            return None
        return ranking.at, StoryList(
            category=category,
            total=len(ranking.all),
            counts={name: len(items) for name, items in ranking.categories.items()},
            feeds=[f for f in ranking.feeds if category is None or f.category == category],
            stories=ranking.all if category is None else ranking.categories[category],
        )

    async def board(self, slug: str, hours: int, limit: int) -> BoardView | None:
        bounds = _bounds(self._clock.now(), hours)
        digest = await self._windows.execute(
            start=bounds[0], end=bounds[-1], day_bounds=bounds, feed_slug=slug
        )
        if not digest.feeds:
            return None
        return BoardView(
            feed=digest.feeds[0],
            captured_at=None,
            previous_captured_at=None,
            next_captured_at=None,
            entries=[_entry(s.members[0], i) for i, s in enumerate(digest.stories[:limit], 1)],
        )
