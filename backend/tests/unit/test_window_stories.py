"""按日、按周聚合和评分。

日报、周报从这里取材（设计文档 6.5 节「聚合与评分」）。查询端口用内存里的假实现代替。
"""

import zlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from buzzhive.content.application.ports import FeedInfo, RankSpan, WindowEntry, WindowScan
from buzzhive.content.application.window_stories import ListWindowStories
from buzzhive.content.domain.stories import (
    IMPORTANT_RANK,
    STREAM_RANK,
    STREAM_WEIGHT,
    fused_score,
    heat,
    position_score,
)
from buzzhive.content.domain.window import Signal, score_days, window_score

START = datetime(2026, 12, 10, 16, tzinfo=UTC)  # 当地 2026-12-11 零点
END = START + timedelta(days=1)


def feed(slug: str, source: str, *, kind: str = "ranking", category: str = "general") -> FeedInfo:
    return FeedInfo(
        id=UUID(int=zlib.crc32(slug.encode())),
        slug=slug,
        name=slug,
        kind=kind,
        item_type="hot_topic" if kind == "ranking" else "flash",
        source_slug=source,
        source_name=source,
        source_homepage=f"https://{source}.test",
        category=category,
        heat_label=None,
    )


WEIBO = feed("weibo-hot", "weibo")
ZHIHU = feed("zhihu-hot", "zhihu")
FLASH = feed("sina-finance-live", "sina-finance", kind="stream", category="finance")


def entry(
    board: FeedInfo,
    title: str,
    *,
    item: int,
    rank: int | None = 1,
    hours: tuple[float, float] = (0.0, 2.0),
    extra: dict[str, Any] | None = None,
) -> WindowEntry:
    start, end = (START + timedelta(hours=h) for h in hours)
    return WindowEntry(
        feed=board,
        item_id=UUID(int=item),
        title=title,
        url=f"https://{board.source_slug}.test/{item}",
        canonical_url=f"https://{board.source_slug}.test/{item}",
        excerpt=None,
        published_at=None,
        extra=extra or {},
        best_rank=rank,
        peak_heat=None,
        seen_from=start,
        seen_to=end,
        spans=(RankSpan(start, end, rank),) if rank is not None else (),
    )


class FakeWindows:
    """WindowQuery 的内存实现：原样返回给定的条目，并记下查询参数。"""

    def __init__(self, entries: Sequence[WindowEntry], snapshots: int = 3) -> None:
        self._scan = WindowScan(
            feeds=list({e.feed.slug: e.feed for e in entries}.values()),
            snapshots=snapshots,
            entries=list(entries),
        )
        self.asked: list[dict[str, object]] = []

    async def feeds(
        self, *, category: str | None = None, source: str | None = None
    ) -> list[FeedInfo]:
        return self._scan.feeds

    async def scan(
        self,
        *,
        start: datetime,
        end: datetime,
        category: str | None = None,
        source: str | None = None,
        cadence: str | None = None,
        feed_slug: str | None = None,
    ) -> WindowScan:
        self.asked.append(
            {"start": start, "end": end, "category": category, "source": source, "cadence": cadence}
        )
        return self._scan

    async def coverage(
        self,
        windows: Sequence[tuple[datetime, datetime]],
        *,
        category: str | None = None,
        source: str | None = None,
        cadence: str | None = None,
    ) -> list[int]:
        return [len(self._scan.entries) for _ in windows]


# ---------------------------------------------------------------- 窗口得分


def test_consistent_second_beats_a_short_peak_then_fortieth() -> None:
    after = START + timedelta(minutes=1)
    surge = [
        Signal("a", START, after, position_score(1)),
        Signal("a", after, END, position_score(40)),
    ]
    stable = [Signal("a", START, END, position_score(2))]
    assert window_score(score_days(stable, [START, END])) > window_score(
        score_days(surge, [START, END])
    )


def test_peaks_are_concurrent_hours_a_union_and_instantaneous_points_have_no_area() -> None:
    noon = START + timedelta(hours=12)
    signals = [
        Signal("a", START, noon, 1),
        Signal("b", noon, END, 1),
        Signal("b", noon, END, 0.7),
        Signal("flash", noon, noon, 0.5),
    ]
    [day] = score_days(signals, [START, END])
    assert day.peak == 1.5
    assert day.hours == 24
    assert day.score == pytest.approx(0.45 * 1.5 + 0.35 + 0.20 * 2.5)


def test_daily_boundaries_follow_local_midnight_even_for_short_days() -> None:
    midnight = START + timedelta(hours=23)
    end = midnight + timedelta(days=1)
    days = score_days([Signal("a", START, end, 1)], [START, midnight, end])
    assert [day.hours for day in days] == [23, 24]
    assert [day.score for day in days] == [1, 1]


@given(score=st.floats(0.001, 1), days=st.integers(1, 7))
def test_weekly_persistence_increases_until_seven_days_and_at_most_doubles(
    score: float, days: int
) -> None:
    bounds = [START + timedelta(days=n) for n in range(8)]
    signals = [Signal("a", START, bounds[days], score)]
    daily = score_days(signals, bounds)
    assert len(daily) == days
    assert window_score(daily) == pytest.approx(score * (1 + (days - 1) / 6))


def test_more_platforms_beat_a_longer_stay() -> None:
    bounds = [START, END]
    sustained = [Signal("a", START, END, position_score(1))]
    brief = [Signal(s, START, START + timedelta(minutes=30), position_score(1)) for s in "abc"]
    assert window_score(score_days(brief, bounds)) > window_score(score_days(sustained, bounds))


# ---------------------------------------------------------------- 窗口内的事件


async def test_window_stories_merge_across_platforms_using_best_ranks() -> None:
    title = "某地发布重要通知，涉及多个行业的从业人员"
    windows = FakeWindows(
        [
            entry(WEIBO, title, item=3, rank=4, hours=(1, 9)),
            entry(ZHIHU, title, item=2, rank=1, hours=(2, 5)),
            entry(WEIBO, "一件只在微博上的事情", item=5, rank=2, hours=(0, 1)),
        ]
    )

    digest = await ListWindowStories(windows).execute(start=START, end=END, category="general")

    assert windows.asked == [
        {"start": START, "end": END, "category": "general", "source": None, "cadence": "daily"}
    ]
    assert (digest.entries, digest.snapshots, len(digest.feeds)) == (3, 3, 2)
    merged, single = digest.stories
    assert [m.entry.feed.slug for m in merged.members] == [
        "zhihu-hot",
        "weibo-hot",
    ]  # 位次分高的在前
    assert merged.sources == 2
    assert merged.id == UUID(int=2)  # 成员里最早入库的条目
    expected = fused_score([("zhihu", position_score(1)), ("weibo", position_score(4))])
    assert merged.score == pytest.approx(expected)
    assert merged.heat == heat(expected)
    assert merged.hours == pytest.approx(8.0)
    mean = (8 * position_score(4) + 3 * position_score(1)) / 24
    assert merged.window_score == pytest.approx(0.65 * expected + 0.35 * mean)
    assert (merged.first_seen_at, merged.last_seen_at) == (
        START + timedelta(hours=1),
        START + timedelta(hours=9),
    )
    assert single.sources == 1
    assert single.hours == pytest.approx(1.0)


async def test_flashes_have_no_time_on_board_and_a_discounted_score() -> None:
    windows = FakeWindows(
        [
            entry(FLASH, "普通快讯", item=1, rank=None, hours=(3, 9)),
            entry(FLASH, "重要快讯", item=2, rank=None, hours=(3, 9), extra={"important": True}),
        ]
    )

    digest = await ListWindowStories(windows).execute(start=START, end=END)

    by_title = {story.members[0].entry.title: story for story in digest.stories}
    assert by_title["普通快讯"].hours == 0
    assert by_title["普通快讯"].score == pytest.approx(STREAM_WEIGHT / (10 + STREAM_RANK))
    assert by_title["重要快讯"].score == pytest.approx(STREAM_WEIGHT / (10 + IMPORTANT_RANK))
    assert [s.members[0].entry.title for s in digest.stories] == ["重要快讯", "普通快讯"]


async def test_stories_are_ordered_by_window_score_then_newest_first() -> None:
    windows = FakeWindows(
        [
            entry(WEIBO, "早上冒出来的事情一", item=1, rank=3, hours=(1, 3)),
            entry(WEIBO, "傍晚冒出来的事情二", item=2, rank=3, hours=(10, 12)),  # 得分相同，较新
            entry(WEIBO, "排在第一名的事情三", item=3, rank=1, hours=(5, 6)),
        ]
    )

    digest = await ListWindowStories(windows).execute(start=START, end=END)

    assert [s.members[0].entry.item_id.int for s in digest.stories] == [3, 2, 1]
    scores = [s.window_score for s in digest.stories]
    assert scores == sorted(scores, reverse=True)


async def test_weak_signals_after_the_first_4000_can_combine_to_win() -> None:
    entries = [entry(WEIBO, chr(0x4E00 + i), item=i + 1, rank=10) for i in range(4000)]
    entries.extend(
        entry(feed(s, s, kind="stream"), "多家报道同一条新闻", item=5000 + i, rank=None)
        for i, s in enumerate(["sina", "eastmoney", "wallstreetcn"])
    )
    digest = await ListWindowStories(FakeWindows(entries)).execute(start=START, end=END)
    assert (digest.entries, len(digest.stories)) == (4003, 4001)
    assert digest.stories[0].sources == 3


async def test_three_first_places_on_different_days_do_not_make_a_concurrent_peak() -> None:
    title = "同一件事情在不同日期登顶"
    windows = FakeWindows(
        [
            entry(WEIBO, title, item=1, hours=(0, 1)),
            entry(ZHIHU, title, item=2, hours=(48, 49)),
            entry(feed("baidu-hot", "baidu"), title, item=3, hours=(96, 97)),
        ]
    )
    digest = await ListWindowStories(windows).execute(start=START, end=START + timedelta(days=7))
    [story] = digest.stories
    assert (story.heat, story.hours, story.sources) == (33, 3, 3)
    assert [peak for _, peak in story.daily_peaks] == [33, 33, 33]


async def test_equal_flashes_rotate_across_hours_and_days() -> None:
    windows = FakeWindows(
        [
            entry(FLASH, str(i), item=i, rank=None, hours=(h, h))
            for i, h in enumerate([1, 2, 2.2, 2.4])
        ]
    )
    digest = await ListWindowStories(windows).execute(start=START, end=END)
    assert [s.id.int for s in digest.stories] == [3, 0, 2, 1]
    weekly = FakeWindows(
        [
            entry(FLASH, str(i), item=i, rank=None, hours=(h, h))
            for i, h in enumerate([1, 25, 26, 27])
        ]
    )
    digest = await ListWindowStories(weekly).execute(start=START, end=START + timedelta(days=7))
    assert [s.id.int for s in digest.stories] == [3, 0, 2, 1]
