"""「一段时间窗口内的事件」的测试：窗口得分，以及按窗口内最高位次聚合的用例。

日报、周报从这里取材（设计文档 6.5 节「聚合与评分」）。查询端口用内存里的假实现代替。
"""

import math
import zlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from buzzhive.content.application.ports import FeedInfo, WindowEntry, WindowScan
from buzzhive.content.application.window_stories import ListWindowStories
from buzzhive.content.domain.stories import (
    FULL_BONUS_HOURS,
    IMPORTANT_RANK,
    STREAM_RANK,
    STREAM_WEIGHT,
    fused_score,
    heat,
    position_score,
    window_score,
)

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
        seen_from=START + timedelta(hours=hours[0]),
        seen_to=START + timedelta(hours=hours[1]),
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
    ) -> WindowScan:
        self.asked.append({"start": start, "end": end, "category": category, "source": source})
        return self._scan

    async def coverage(
        self,
        windows: Sequence[tuple[datetime, datetime]],
        *,
        category: str | None = None,
        source: str | None = None,
    ) -> list[int]:
        return [len(self._scan.entries) for _ in windows]


# ---------------------------------------------------------------- 窗口得分


def test_window_score_bonus_grows_logarithmically_and_caps_at_a_day() -> None:
    assert window_score(0.5, 0) == 0.5
    assert window_score(0.5, -3) == 0.5  # 时长不会是负的加成
    assert window_score(0.5, FULL_BONUS_HOURS) == pytest.approx(1.0)
    assert window_score(0.5, 24 * 7) == pytest.approx(1.0)  # 在榜一整周也只是翻倍
    assert window_score(1.0, 2) == pytest.approx(1.34, abs=0.01)
    assert window_score(1.0, 6) == pytest.approx(1.60, abs=0.01)


@given(
    score=st.floats(0, 10, allow_nan=False),
    shorter=st.floats(0, 200, allow_nan=False),
    longer=st.floats(0, 200, allow_nan=False),
)
def test_window_score_is_monotonic_and_at_most_doubles(
    score: float, shorter: float, longer: float
) -> None:
    shorter, longer = sorted((shorter, longer))
    assert score <= window_score(score, shorter) <= window_score(score, longer) <= 2 * score + 1e-12


def test_more_platforms_beat_a_longer_stay() -> None:
    """时长只是修正，不能盖过位次与平台数（这是封顶的理由）。"""
    one_platform_all_day = window_score(position_score(1), 24)
    three_platforms_briefly = window_score(3 * position_score(1), 0.5)
    assert three_platforms_briefly > one_platform_all_day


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

    assert windows.asked == [{"start": START, "end": END, "category": "general", "source": None}]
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
    assert merged.hours == pytest.approx(8.0)  # 取成员里在榜最久的
    assert merged.window_score == pytest.approx(window_score(expected, 8.0))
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


async def test_entry_limit_keeps_the_best_entries_but_reports_the_full_count() -> None:
    entries = [
        entry(WEIBO, f"第{chr(0x4E00 + i)}条完全不同的热搜标题", item=i + 1, rank=i + 1)
        for i in range(10)
    ]
    windows = FakeWindows(entries)

    digest = await ListWindowStories(windows, entry_limit=4).execute(start=START, end=END)

    assert digest.entries == 10  # 读数是截断之前的条目数
    kept = sorted(m.entry.best_rank or 0 for s in digest.stories for m in s.members)
    assert kept == [1, 2, 3, 4]


def test_window_score_formula_matches_its_docstring() -> None:
    for hours in (0.5, 2, 6, 12, 24):
        bonus = min(1.0, math.log1p(hours) / math.log1p(FULL_BONUS_HOURS))
        assert window_score(1.0, hours) == pytest.approx(1 + bonus)
