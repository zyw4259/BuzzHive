"""解读（编辑上下文）领域逻辑的测试：范围、档期、选稿与概况、稿件校对、模板撰写、刊期状态机。

全部是纯逻辑，不碰 I/O。对应设计文档 6.5 节。性质测试用 Hypothesis：
档期首尾相接、选稿的配额与平台上限、半截 JSON 的解析永远不会「编出」原文里没有的字。
"""

import json
import math
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from random import Random
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from buzzhive.editorial.application.prompts import render_dossier
from buzzhive.editorial.domain.draft import (
    Limits,
    Review,
    Severity,
    citations,
    extract_json,
    normalize_citations,
    parse_partial,
    preview,
    review,
    salvage,
    strip_citations,
    trim_dangling,
)
from buzzhive.editorial.domain.edition import (
    MAX_ATTEMPTS,
    Edition,
    EditionStateError,
    EditionStatus,
    Manuscript,
    ReportInfo,
    Usage,
    Writer,
)
from buzzhive.editorial.domain.material import (
    MIN_SOURCE_CAP,
    SOURCE_SHARE,
    Candidate,
    WindowStats,
    material_limit,
    number,
    select,
    summarize,
)
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope, ScopeKind
from buzzhive.editorial.domain.template import compose_template
from tests.editorial_support import (
    DAY,
    NOW,
    SOURCES,
    TZ,
    WEEK,
    candidate,
    dossier,
    draft_of,
    draft_payload,
    next_id,
    payload_of,
    sample_dossier,
)

DAILY, WEEKLY = EditionKind.DAILY, EditionKind.WEEKLY


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)  # pyright: ignore[reportArgumentType]


# ---------------------------------------------------------------- 范围


@pytest.mark.parametrize(
    ("key", "scope"),
    [
        ("all", Scope(ScopeKind.ALL)),
        ("category:tech", Scope(ScopeKind.CATEGORY, "tech")),
        ("source:weibo", Scope(ScopeKind.SOURCE, "weibo")),
    ],
)
def test_scope_key_round_trips(key: str, scope: Scope) -> None:
    assert Scope.parse(key) == scope
    assert scope.key == key
    assert Scope.parse(scope.key) == scope


def test_scope_tells_category_or_source() -> None:
    assert (Scope.all().category, Scope.all().source) == (None, None)
    tech = Scope.parse("category:tech")
    assert (tech.category, tech.source) == ("tech", None)
    weibo = Scope.parse("source:weibo")
    assert (weibo.category, weibo.source) == (None, "weibo")


@pytest.mark.parametrize(
    "key", ["", "ALL", "all:x", "category", "category:", "source:", "weibo", "tag:x", ":tech"]
)
def test_scope_parse_rejects_bad_keys(key: str) -> None:
    with pytest.raises(ValueError, match="范围"):
        Scope.parse(key)


def test_scope_value_is_required_exactly_when_not_all() -> None:
    with pytest.raises(ValueError, match="全网不带取值"):
        Scope(ScopeKind.ALL, "x")
    with pytest.raises(ValueError, match="全网不带取值"):
        Scope(ScopeKind.SOURCE)
    with pytest.raises(ValueError, match="全网不带取值"):
        Scope(ScopeKind.CATEGORY)


# ---------------------------------------------------------------- 档期

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_daily_period_is_a_local_calendar_day() -> None:
    day = Period.parse(DAILY, "2026-12-12", SHANGHAI)

    assert (day.start, day.end) == (utc(2026, 12, 11, 16), utc(2026, 12, 12, 16))
    assert day.first_day == day.last_day == date(2026, 12, 12)
    assert day.label == "2026年12月12日 星期六"
    # 当地零点属于新的一天，零点前一秒属于前一天
    assert Period.containing(DAILY, utc(2026, 12, 11, 16), SHANGHAI) == day
    assert Period.containing(DAILY, utc(2026, 12, 11, 15, 59, 59), SHANGHAI).key == "2026-12-11"


def test_weekly_period_runs_from_monday_to_monday() -> None:
    week = Period.parse(WEEKLY, "2026-W50", SHANGHAI)

    assert (week.start, week.end) == (utc(2026, 12, 6, 16), utc(2026, 12, 13, 16))
    assert (week.first_day, week.last_day) == (date(2026, 12, 7), date(2026, 12, 13))
    assert week.label == "2026年第50周（12月7日至12月13日）"
    assert Period.containing(WEEKLY, utc(2026, 12, 11, 8), SHANGHAI) == week
    # 周日深夜仍属这一周，周一零点属于下一周
    assert Period.containing(WEEKLY, utc(2026, 12, 13, 15, 59), SHANGHAI) == week
    assert Period.containing(WEEKLY, utc(2026, 12, 13, 16), SHANGHAI).key == "2026-W51"


def test_weekly_key_follows_the_iso_year_across_new_year() -> None:
    # 2027 年 1 月 2 日（周六）还在 2026 年的第 53 周里
    week = Period.containing(WEEKLY, utc(2027, 1, 2, 4), SHANGHAI)

    assert week.key == "2026-W53"
    assert (week.first_day, week.last_day) == (date(2026, 12, 28), date(2027, 1, 3))
    assert week.label == "2026年第53周（12月28日至1月3日）"
    assert week.previous(SHANGHAI).key == "2026-W52"
    assert Period.parse(WEEKLY, "2026-W53", SHANGHAI) == week


def test_previous_days_cutoff_and_closed() -> None:
    week = Period.parse(WEEKLY, "2026-W50", SHANGHAI)
    assert week.previous(SHANGHAI).key == "2026-W49"
    assert week.previous(SHANGHAI).end == week.start

    days = week.days(SHANGHAI)
    assert [d.key for d in days] == [f"2026-12-{n:02d}" for n in range(7, 14)]
    assert all(d.kind is DAILY for d in days)
    assert (days[0].start, days[-1].end) == (week.start, week.end)
    assert all(a.end == b.start for a, b in pairwise(days))

    day = Period.parse(DAILY, "2026-12-11", SHANGHAI)
    assert day.days(SHANGHAI) == [day]
    assert day.previous(SHANGHAI).key == "2026-12-10"
    # 档期还没结束：素材截至现在，不是定稿；结束之后截至终点
    during = day.start + timedelta(hours=16)
    assert day.cutoff(during) == during
    assert not day.closed(during)
    assert day.cutoff(day.end + timedelta(hours=3)) == day.end
    assert day.closed(day.end)  # 终点不含在档期内


@pytest.mark.parametrize(
    ("kind", "key"),
    [
        (DAILY, ""),
        (DAILY, "2026-12-1"),
        (DAILY, "2026/12/12"),
        (DAILY, "2026-13-01"),
        (DAILY, "2026-02-30"),
        (DAILY, "2026-W50"),
        (WEEKLY, "2026-12-12"),
        (WEEKLY, "2026-W5"),
        (WEEKLY, "2026-w50"),
        (WEEKLY, "2026-W00"),
        (WEEKLY, "2025-W53"),  # 2025 年只有 52 周
        (WEEKLY, "2026-W50 "),
    ],
)
def test_period_parse_rejects_bad_keys(kind: EditionKind, key: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 —— 各种写错的方式报的文字不一样
        Period.parse(kind, key, SHANGHAI)


def test_days_follow_local_midnight_across_daylight_saving_changes() -> None:
    berlin = ZoneInfo("Europe/Berlin")
    spring = Period.parse(DAILY, "2026-03-29", berlin)  # 夏令时开始：这一天只有 23 小时
    autumn = Period.parse(DAILY, "2026-10-25", berlin)  # 夏令时结束：这一天有 25 小时

    assert spring.end - spring.start == timedelta(hours=23)
    assert autumn.end - autumn.start == timedelta(hours=25)
    week = Period.containing(WEEKLY, spring.start, berlin)
    assert week.end - week.start == timedelta(days=7) - timedelta(hours=1)
    assert sum((d.end - d.start for d in week.days(berlin)), timedelta()) == week.end - week.start


_ZONES = st.sampled_from(
    ["Asia/Shanghai", "UTC", "Europe/Berlin", "America/New_York", "America/Santiago"]
)
_MOMENTS = st.datetimes(
    min_value=datetime(1990, 1, 1), max_value=datetime(2090, 1, 1), timezones=st.just(UTC)
)


@given(moment=_MOMENTS, zone=_ZONES, kind=st.sampled_from(EditionKind))
def test_the_period_containing_a_moment_contains_it_and_round_trips(
    moment: datetime, zone: str, kind: EditionKind
) -> None:
    tz = ZoneInfo(zone)
    period = Period.containing(kind, moment, tz)

    assert period.start <= moment < period.end
    assert Period.parse(kind, period.key, tz) == period
    assert period.cutoff(moment) == moment
    assert not period.closed(moment)
    assert period.closed(period.end)


@given(moment=_MOMENTS, zone=_ZONES, kind=st.sampled_from(EditionKind))
def test_consecutive_periods_tile_time_without_gaps_or_overlaps(
    moment: datetime, zone: str, kind: EditionKind
) -> None:
    tz = ZoneInfo(zone)
    period = Period.containing(kind, moment, tz)
    following = Period.containing(kind, period.end, tz)

    assert following.start == period.end
    assert following.previous(tz) == period
    assert period.previous(tz).end == period.start
    days = period.days(tz)
    assert len(days) == (7 if kind is WEEKLY else 1)
    assert (days[0].start, days[-1].end) == (period.start, period.end)
    assert all(a.end == b.start for a, b in pairwise(days))


# ---------------------------------------------------------------- 选稿

CATEGORY_SOURCES = {
    "general": ("weibo", "zhihu", "baidu"),
    "tech": ("github", "v2ex", "hackernews"),
    "finance": ("sina-finance", "wallstreetcn", "eastmoney"),
}


def in_order(sources: list[str]) -> list[Candidate]:
    """按给定的先后造候选，排在前面的得分高。"""
    count = len(sources)
    return [candidate(f"候选{i}", s, score=float(count - i)) for i, s in enumerate(sources)]


@given(
    sources=st.lists(st.sampled_from(sorted(SOURCES)), max_size=80),
    limit=st.integers(-1, 70),
    by_category=st.booleans(),
)
def test_select_returns_an_ordered_subset_of_the_expected_size(
    sources: list[str], limit: int, by_category: bool
) -> None:
    candidates = in_order(sources)

    picked = select(candidates, limit, by_category=by_category)

    positions = [candidates.index(story) for story in picked]
    assert positions == sorted(set(positions))  # 保持得分顺序，没有重复
    assert len(picked) == min(max(limit, 0), len(candidates))


@given(
    count=st.integers(0, 80),
    limit=st.integers(0, 70),
    source=st.sampled_from(sorted(SOURCES)),
    by_category=st.booleans(),
)
def test_a_single_source_simply_yields_the_top_of_the_list(
    count: int, limit: int, source: str, by_category: bool
) -> None:
    candidates = in_order([source] * count)
    assert select(candidates, limit, by_category=by_category) == candidates[:limit]


@settings(max_examples=60)
@given(
    limit=st.integers(3, 60),
    widths=st.tuples(st.integers(2, 3), st.integers(2, 3), st.integers(2, 3)),
    rng=st.randoms(use_true_random=False),
)
def test_all_scope_shares_places_between_categories_and_caps_each_source(
    limit: int, widths: tuple[int, int, int], rng: Random
) -> None:
    """每个领域有好几个平台、条目都足够时：领域之间平分名额，同一平台不超过上限。"""
    layout = {
        category: slugs[:width]
        for (category, slugs), width in zip(CATEGORY_SOURCES.items(), widths, strict=True)
    }
    pool = [slug for slugs in layout.values() for slug in slugs for _ in range(limit)]
    rng.shuffle(pool)
    candidates = in_order(pool)

    picked = select(candidates, limit, by_category=True)

    assert len(picked) == limit
    per_category = Counter(story.lead.category for story in picked)
    per_source = Counter(story.lead.source_slug for story in picked)
    for category, slugs in layout.items():
        quota = per_category[category]
        assert limit // 3 <= quota <= limit // 3 + 1
        # 一个平台至多占这一层平均份额的 1.5 倍，但至少能放两件
        cap = max(MIN_SOURCE_CAP, math.ceil(SOURCE_SHARE * quota / len(slugs)))
        assert all(per_source[slug] <= cap for slug in slugs), (quota, cap, per_source)


def test_a_slow_board_cannot_crowd_out_the_other_categories() -> None:
    # GitHub 的条目在榜一整天，得分全排在最前；不分领域的话快讯一件也进不来
    github = [candidate(f"仓库{i}", "github", score=100.0 - i) for i in range(30)]
    weibo = [candidate(f"热搜{i}", "weibo", score=50.0 - i) for i in range(30)]
    flashes = [candidate(f"快讯{i}", "sina-finance", score=20.0 - i) for i in range(30)]
    candidates = github + weibo + flashes

    flat = Counter(s.lead.category for s in select(candidates, 30, by_category=False))
    layered = Counter(s.lead.category for s in select(candidates, 30, by_category=True))

    assert flat["finance"] == 0
    assert layered == {"tech": 10, "general": 10, "finance": 10}


def test_places_a_category_cannot_fill_go_to_the_next_best() -> None:
    tech = [
        candidate(f"技术{i}", "github" if i % 2 else "v2ex", score=100.0 - i) for i in range(40)
    ]
    finance = [candidate("唯一一条快讯", "sina-finance", score=1.0)]

    picked = select(tech + finance, 20, by_category=True)

    # 金融只有一件：它的另外九个名额按得分补给技术
    assert picked == [*tech[:19], *finance]


def test_selection_is_reproducible() -> None:
    candidates = in_order([slug for slug in sorted(SOURCES) for _ in range(12)])
    assert select(candidates, 40, by_category=True) == select(candidates, 40, by_category=True)


def test_number_gives_materials_refs_in_order() -> None:
    stories = [candidate("甲"), candidate("乙"), candidate("丙")]

    materials = number(stories)

    assert [m.ref for m in materials] == ["S1", "S2", "S3"]
    assert [m.story for m in materials] == stories
    assert number([]) == ()


@pytest.mark.parametrize(
    ("scope", "kind", "limit"),
    [
        (Scope.all(), DAILY, 40),
        (Scope.all(), WEEKLY, 60),
        (Scope(ScopeKind.CATEGORY, "tech"), DAILY, 40),
        (Scope(ScopeKind.CATEGORY, "tech"), WEEKLY, 60),
        (Scope(ScopeKind.SOURCE, "weibo"), DAILY, 30),
        (Scope(ScopeKind.SOURCE, "weibo"), WEEKLY, 45),
    ],
)
def test_material_limit_follows_the_design_table(
    scope: Scope, kind: EditionKind, limit: int
) -> None:
    assert material_limit(scope, kind) == limit


# ---------------------------------------------------------------- 概况


def test_summarize_counts_sources_and_cross_platform_stories() -> None:
    start = DAY.start
    a = candidate("甲", "weibo", "zhihu", first_seen=start + timedelta(minutes=30))
    b = candidate("乙", "weibo", first_seen=start + timedelta(minutes=90))
    c = candidate("丙", "github", first_seen=start + timedelta(minutes=95))
    # 同一个仓库同时在 GitHub 日榜与周榜上：同一数据源只算一次
    d = candidate("丁", "github", "github", first_seen=start + timedelta(hours=5, minutes=59))

    stats = summarize([a, b, c, d], [a, c], period=DAY, feeds=5, snapshots=7, entries=9)

    assert (stats.feeds, stats.snapshots, stats.entries) == (5, 7, 9)
    assert (stats.stories, stats.multi_source, stats.selected, stats.sources) == (4, 1, 2, 3)
    # 按事件数从多到少，一样多的按 slug 排，保证同样的输入总得到同样的顺序
    assert [
        (t.source_slug, t.source_name, t.category, t.stories, t.selected) for t in stats.by_source
    ] == [
        ("github", "GitHub", "tech", 2, 1),
        ("weibo", "微博", "general", 2, 1),
        ("zhihu", "知乎", "general", 1, 1),
    ]
    # 日报按小时分桶，从档期的起点量起，只列有事件的桶
    assert stats.bucket_seconds == 3600
    assert stats.rhythm == (
        (start, 1),
        (start + timedelta(hours=1), 2),
        (start + timedelta(hours=5), 1),
    )


def test_weekly_rhythm_uses_local_days() -> None:
    first = candidate("乙", first_seen=WEEK.start + timedelta(minutes=30))
    third = candidate("丙", first_seen=WEEK.start + timedelta(days=2, hours=23))

    stats = summarize([first, third], [], period=WEEK, feeds=1, snapshots=1, entries=3)

    assert stats.bucket_seconds == 86400
    assert stats.rhythm == ((WEEK.start, 1), (WEEK.start + timedelta(days=2), 1))
    assert all(at.astimezone(TZ).hour == 0 for at, _ in stats.rhythm)  # 每一格正好是当地的一天
    assert stats.selected == 0


def test_stories_already_on_board_at_the_start_are_carried_not_new() -> None:
    # 取材时「最早在榜」被截在档期起点上：等于（或早于）起点的，是从上一期延续下来的
    carried = candidate("甲", first_seen=DAY.start)
    earlier = candidate("乙", first_seen=DAY.start - timedelta(hours=3))
    fresh = candidate("丙", first_seen=DAY.start + timedelta(minutes=1))

    stats = summarize([carried, earlier, fresh], [], period=DAY, feeds=1, snapshots=1, entries=3)

    assert stats.carried == 2
    assert stats.rhythm == ((DAY.start, 1),)  # 不会让每一期都像是在零点爆发了一次
    assert stats.stories == 3


@settings(max_examples=40)
@given(
    layouts=st.lists(
        st.lists(st.sampled_from(sorted(SOURCES)), min_size=1, max_size=3), max_size=25
    ),
    kind=st.sampled_from(EditionKind),
    rng=st.randoms(use_true_random=False),
)
def test_summarize_does_not_depend_on_the_order_of_its_input(
    layouts: list[list[str]], kind: EditionKind, rng: Random
) -> None:
    period = DAY if kind is DAILY else WEEK
    stories = [
        candidate(f"事{i}", *slugs, first_seen=period.start + timedelta(minutes=37 * i))
        for i, slugs in enumerate(layouts)
    ]
    selected = stories[::2]
    shuffled = stories.copy()
    rng.shuffle(shuffled)

    def stats_of(items: list[Candidate]) -> WindowStats:
        return summarize(items, selected, period=period, feeds=3, snapshots=4, entries=5)

    stats = stats_of(stories)
    assert stats_of(shuffled) == stats
    # 每件事要么是这一期新出现的（记在某个时间桶里），要么是从上一期延续下来的
    assert sum(count for _, count in stats.rhythm) + stats.carried == len(stories)
    assert [at for at, _ in stats.rhythm] == sorted({at for at, _ in stats.rhythm})


# ---------------------------------------------------------------- 素材编号


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("上了热搜[S1]", "上了热搜[S1]"),
        ("上了热搜 [S1]", "上了热搜[S1]"),
        ("两个平台都有 [S1,S2]", "两个平台都有[S1][S2]"),
        ("两个平台都有[S1，S2]", "两个平台都有[S1][S2]"),
        ("两个平台都有[S1、S2]", "两个平台都有[S1][S2]"),
        ("两个平台都有[S1; S2 S3]", "两个平台都有[S1][S2][S3]"),
        ("全角括号【S3】", "全角括号[S3]"),
        ("小写[s4]", "小写[S4]"),
        ("前导零[S07]", "前导零[S7]"),
        ("相邻 [S1] [S2]", "相邻[S1][S2]"),
        ("不是编号的方括号[注]与【独家】", "不是编号的方括号[注]与【独家】"),
    ],
)
def test_normalize_citations_unifies_all_spellings(raw: str, canonical: str) -> None:
    assert normalize_citations(raw) == canonical


def test_citations_strip_and_trim() -> None:
    assert citations("甲[S1]乙[S2][S1]丙[S10]") == ["S1", "S2", "S10"]
    assert citations("没有编号[注]") == []
    assert strip_citations("热搜[S1][S2]。后文[S3]") == "热搜。后文"
    # 流式输出时末尾写到一半的编号要去掉，写完整的留着
    assert trim_dangling("正文[S") == "正文"
    assert trim_dangling("正文[S1") == "正文"
    assert trim_dangling("正文【S1") == "正文"
    assert trim_dangling("正文[S1]") == "正文[S1]"
    assert trim_dangling("正文[S1]，接着写") == "正文[S1]，接着写"


# ---------------------------------------------------------------- 校对

D10 = sample_dossier(10)
FACTS = render_dossier(D10, TZ)
REFS = D10.refs


def check(payload: object) -> Review:
    return review(payload, refs=REFS, facts=FACTS)


def edited(path: str, value: object, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """改稿件里的一处。path 形如 sections.0.paragraphs.1。"""
    payload = payload if payload is not None else draft_payload()
    *parents, last = path.split(".")
    node: Any = payload
    for part in parents:
        node = node[int(part)] if part.isdigit() else node[part]
    if last.isdigit():
        node[int(last)] = value
    else:
        node[last] = value
    return payload


def test_a_well_formed_draft_passes_review_cleanly() -> None:
    outcome = check(draft_payload())

    assert outcome.problems == ()
    assert outcome.draft is not None
    assert outcome.draft == draft_of(draft_payload())
    assert outcome.draft.refs == ["S1", "S2", "S3"]
    assert outcome.draft.sections[0].refs == ["S1", "S2"]  # 每一栏的素材由程序从正文推出


_LONG = "长" * 60
_ERRORS: list[tuple[str, object, str, str]] = [
    ("highlights.0", "这一条指向一件不存在的事。[S99]", "highlights[0]", "S99 不在素材里"),
    ("lead", f"导语里只有一个不存在的编号{_LONG}[S11]", "lead", "S11 不在素材里"),
    ("lead", f"导语没有标注任何依据{_LONG}", "lead", "没有标注依据"),
    ("highlights.2", "这一条要点没有编号", "highlights[2]", "没有标注依据"),
    (
        "sections.1.paragraphs.0",
        f"这一段没有依据{_LONG}",
        "sections[1].paragraphs[0]",
        "没有标注依据",
    ),
    ("watch.0", "接下来可能还会有进展", "watch[0]", "没有标注依据"),
    ("headline", "标题里带了编号[S1]", "headline", "标题里不要带素材编号"),
    ("sections.0.kicker", "点题的一句带了编号【S2】", "sections[0].kicker", "不要带素材编号"),
    ("highlights", ["只有一条[S1]", "两条[S2]"], "highlights", "3 到 6 条"),
    ("highlights", [f"要点[S{i}]" for i in range(1, 8)], "highlights", "3 到 6 条"),
    ("sections", [draft_payload()["sections"][0]], "sections", "2 到 6 栏"),
    ("sections", draft_payload()["sections"] * 4, "sections", "2 到 6 栏"),
    ("sections.0.paragraphs", [f"段落{_LONG}[S1]"] * 5, "sections[0].paragraphs", "1 到 4 条"),
    ("sections.0.paragraphs", [], "sections[0].paragraphs", "1 到 4 条"),
    ("watch", [f"留意[S{i}]" for i in range(1, 6)], "watch", "0 到 4 条"),
    ("lead", 42, "lead", "非空的文字"),
    ("lead", "   ", "lead", "非空的文字"),
    ("headline", None, "headline", "非空的文字"),
    ("highlights", "不是数组[S1]", "highlights", "数组"),
    ("sections", {"title": "不是数组"}, "sections", "数组"),
    ("sections.0", "不是对象", "sections[0]", "对象"),
    ("sections.0.title", "", "sections[0].title", "非空的文字"),
    ("sections.0.paragraphs.0", "长" * 901 + "[S1]", "sections[0].paragraphs[0]", "太长了"),
]


@pytest.mark.parametrize(("path", "value", "where", "message"), _ERRORS)
def test_every_mandatory_rule_blocks_publication(
    path: str, value: object, where: str, message: str
) -> None:
    outcome = check(edited(path, value))

    assert outcome.draft is None
    assert any(p.path == where and message in p.message for p in outcome.errors), [
        str(p) for p in outcome.problems
    ]


@pytest.mark.parametrize("raw", [None, [], "一段文字", 42])
def test_output_that_is_not_an_object_is_an_error(raw: object) -> None:
    outcome = check(raw)
    assert outcome.draft is None
    assert [str(p) for p in outcome.errors] == ["输出不是一个 JSON 对象"]


def test_watch_is_optional_but_required_fields_are_not() -> None:
    without_watch = draft_payload()
    del without_watch["watch"]
    assert check(without_watch).errors == []

    for name in ("headline", "lead", "highlights", "sections"):
        payload = draft_payload()
        del payload[name]
        assert any(p.path == name for p in check(payload).errors), name


def test_unverified_numbers_are_a_warning_that_does_not_block() -> None:
    lead = "据说这件事牵涉 4321 人，讨论量是平时的 3.7 倍，相关说法已经在好几个平台上流传。[S1]"
    outcome = check(edited("lead", lead))

    assert outcome.errors == []
    assert outcome.draft is not None
    [warning] = outcome.warnings
    assert warning.path == "lead"
    assert "3.7、4321" in warning.message


def test_numbers_from_the_material_single_digits_and_common_numbers_pass() -> None:
    heat = D10.materials[0].story.heat  # 素材清单里写着「最高热度 90」
    lead = (
        f"这件事最高热度 {heat}，参与讨论的有 12,345 人，同时出现在 3 个平台，在榜 2.0 小时；"
        "一天 24 小时里热度满分 100 的事并不多，GPT-4o 和 iPhone17 的讨论也在其中。[S1]"
    )
    outcome = check(edited("lead", lead))
    assert outcome.problems == ()


def test_lengths_outside_the_suggested_range_are_only_notes() -> None:
    payload = edited("headline", "大事")
    edited("sections.0.paragraphs.0", "太短了。[S1]", payload)

    outcome = check(payload)

    assert outcome.draft is not None
    assert outcome.errors == outcome.warnings == []
    assert {(p.severity, p.path) for p in outcome.problems} == {
        (Severity.NOTE, "headline"),
        (Severity.NOTE, "sections[0].paragraphs[0]"),
    }


def test_review_normalizes_citation_spellings_before_checking() -> None:
    outcome = check(edited("highlights.0", "头一件事在几个平台同时登上榜单前列 【S1，s2】"))

    assert outcome.draft is not None
    assert outcome.draft.highlights[0] == "头一件事在几个平台同时登上榜单前列[S1][S2]"


def test_few_materials_relax_the_minimum_counts() -> None:
    assert Limits.for_materials(8) == Limits()
    assert Limits.for_materials(7).highlights[0] == Limits.for_materials(7).sections[0] == 1

    payload = draft_payload(("S1",))
    payload["highlights"] = payload["highlights"][:1]
    payload["sections"] = payload["sections"][:1]
    three = sample_dossier(3)

    assert review(payload, refs=three.refs, facts=render_dossier(three, TZ)).errors == []
    assert check(payload).draft is None  # 十件素材时，一条要点、一栏正文不够


# ---------------------------------------------------------------- 抢救


def test_salvage_drops_unknown_refs_and_ungrounded_text() -> None:
    payload = draft_payload()
    payload["headline"] = "标题也带了编号 [S1]"
    payload["highlights"] = ["只指向不存在的素材。[S99]", "有依据的要点。[S2]", "没有编号的要点。"]
    payload["sections"][0]["kicker"] = "点题[S1]"
    payload["sections"][0]["paragraphs"] = ["这一段一半有依据。[S1][S42]", "这一段没有依据。"]
    payload["sections"][1]["paragraphs"] = ["这一栏全都没有依据。"]
    payload["watch"] = ["留意不存在的事[S77]"]

    draft = salvage(payload, refs=REFS)

    assert draft is not None
    assert draft.headline == "标题也带了编号"
    assert draft.highlights == ("有依据的要点。[S2]",)
    assert [(s.title, s.kicker, s.paragraphs) for s in draft.sections] == [
        ("公共话题", "点题", ("这一段一半有依据。[S1]",))
    ]
    assert draft.watch == ()
    # 抢救出来的稿件不再有不存在的编号，也不再有没有依据的文字
    left = review(payload_of(draft), refs=REFS, facts=FACTS)
    assert not [p for p in left.errors if "不在素材里" in p.message or "没有标注依据" in p.message]


def test_salvage_keeps_within_the_count_limits() -> None:
    payload = draft_payload()
    payload["highlights"] = [f"要点{i}[S1]" for i in range(9)]
    payload["sections"] = [payload["sections"][0]] * 8
    payload["sections"][0] = {**payload["sections"][0], "paragraphs": ["段落[S2]"] * 6}
    payload["watch"] = ["留意[S3]"] * 6

    draft = salvage(payload, refs=REFS)

    assert draft is not None
    assert (len(draft.highlights), len(draft.sections), len(draft.watch)) == (6, 6, 4)
    assert len(draft.sections[0].paragraphs) == 4


_HOPELESS: list[Callable[[dict[str, Any]], object]] = [
    lambda p: p.pop("headline"),
    lambda p: p.update(headline="[S1]"),
    lambda p: p.update(headline=["不是文字"]),
    lambda p: p.update(lead="导语没有任何编号"),
    lambda p: p.update(lead="导语只有不存在的编号[S99]"),
    lambda p: p.update(sections="不是数组"),
    lambda p: p.update(sections=[{"title": "", "paragraphs": ["有依据[S1]"]}]),
    lambda p: p.update(sections=[{"title": "栏目", "paragraphs": ["没有依据"]}, "不是对象"]),
]


@pytest.mark.parametrize("spoil", _HOPELESS)
def test_salvage_gives_up_without_headline_lead_or_a_section(
    spoil: Callable[[dict[str, Any]], object],
) -> None:
    payload = draft_payload()
    spoil(payload)
    assert salvage(payload, refs=REFS) is None


@pytest.mark.parametrize("raw", [None, "文字", ["列表"]])
def test_salvage_needs_an_object(raw: object) -> None:
    assert salvage(raw, refs=REFS) is None


# ---------------------------------------------------------------- 解析模型的输出


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": {"b": [1, 2]}}\n```', {"a": {"b": [1, 2]}}),
        ('好的，下面是 JSON：\n{"headline": "标题"}\n希望对你有帮助。', {"headline": "标题"}),
        ("完全不是 JSON", None),
        ("{写坏了}", None),
        ('{"a": 1', None),
        ("}{", None),
        ("", None),
    ],
)
def test_extract_json(text: str, parsed: object) -> None:
    assert extract_json(text) == parsed


def _is_partial_of(partial: object, original: object) -> bool:
    """partial 是不是 original「写到一半」的样子：写完的部分与原文一致，最后一项可以只写了开头。"""
    if partial is None:
        return True  # 冒号后面还没写出值
    if isinstance(partial, str):
        return isinstance(original, str) and original.startswith(partial)
    if isinstance(partial, list):
        if not isinstance(original, list):
            return False
        got, full = cast(list[object], partial), cast(list[object], original)
        if not got:
            return True
        last = len(got) - 1
        return (
            len(got) <= len(full)
            and got[:last] == full[:last]
            and _is_partial_of(got[last], full[last])
        )
    if isinstance(partial, dict):
        if not isinstance(original, dict):
            return False
        got_map, full_map = cast(dict[str, object], partial), cast(dict[str, object], original)
        keys = list(got_map)
        if not keys:
            return True
        return (
            keys == list(full_map)[: len(keys)]
            and all(got_map[key] == full_map[key] for key in keys[:-1])
            and _is_partial_of(got_map[keys[-1]], full_map[keys[-1]])
        )
    return False


_KEYS = st.sampled_from(
    ["headline", "lead", "highlights", "sections", "title", "paragraphs", "备注", 'a"b', "c\\d"]
)
_SPECIAL = st.sampled_from(list('"\\/\n\t\r\b\f{}[]:,【】「」 S1'))


def _documents(chars: st.SearchStrategy[str]) -> st.SearchStrategy[dict[str, Any]]:
    """形状像稿件的 JSON 文档：嵌套的对象、数组与文字。"""
    text = st.text(chars, max_size=12)
    values = st.recursive(
        text,
        lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_KEYS, inner, max_size=3),
        max_leaves=8,
    )
    return st.dictionaries(_KEYS, values, min_size=1, max_size=4)


_BMP = st.one_of(
    _SPECIAL,
    st.characters(min_codepoint=0x4E00, max_codepoint=0x9FFF),
    st.characters(max_codepoint=0xFFFF, exclude_categories=["Cs"]),
)
_ANY = st.one_of(_SPECIAL, st.characters(exclude_categories=["Cs"]))


def _assert_every_prefix_is_faithful(document: dict[str, Any], *, ensure_ascii: bool) -> None:
    text = json.dumps(document, ensure_ascii=ensure_ascii)
    for cut in range(len(text) + 1):
        parsed = parse_partial(text[:cut])  # 无论截在哪里都不抛异常
        if parsed is not None:
            assert isinstance(parsed, dict), text[:cut]
            assert _is_partial_of(parsed, document), (text[:cut], parsed)
    assert parse_partial(text) == document


@settings(max_examples=60)
@given(document=_documents(_ANY))
def test_parse_partial_never_invents_content_utf8(document: dict[str, Any]) -> None:
    _assert_every_prefix_is_faithful(document, ensure_ascii=False)


@settings(max_examples=60)
@given(document=_documents(_BMP))
def test_parse_partial_never_invents_content_ascii_escaped(document: dict[str, Any]) -> None:
    _assert_every_prefix_is_faithful(document, ensure_ascii=True)


def test_parse_partial_does_not_split_a_surrogate_pair() -> None:
    _assert_every_prefix_is_faithful({"headline": "笑😀了"}, ensure_ascii=True)


@given(text=st.text(max_size=80))
def test_parse_partial_never_raises_on_arbitrary_text(text: str) -> None:
    parse_partial(text)


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ('{"headline": "标题", "le', {"headline": "标题"}),  # 截在键的中间
        ('{"headline": "甲\\', {"headline": "甲"}),  # 截在转义符中间
        ('{"headline": "甲\\"乙', {"headline": '甲"乙'}),
        ('{"headline": "甲\\u4e', {"headline": "甲"}),  # 截在 \uXXXX 中间
        ('{"headline": "甲\\u4e59', {"headline": "甲乙"}),
        ('{"headline": "标题",', {"headline": "标题"}),  # 截在逗号后
        ('{"headline": "标题", ', {"headline": "标题"}),
        ('{"headline":', {"headline": None}),  # 截在冒号后
        ('{"highlights": [', {"highlights": []}),
        ('{"highlights": ["一[S1]", "二', {"highlights": ["一[S1]", "二"]}),
        (
            '前面的说明 {"sections": [{"title": "栏", "paragraphs": ["第一段", "第',
            {"sections": [{"title": "栏", "paragraphs": ["第一段", "第"]}]},
        ),
        ('{"a": tr', {"a": None}),  # 写到一半的 true：退回到冒号，值记为还没写
        ("还没有开始输出", None),
        ("", None),
    ],
)
def test_parse_partial_examples(text: str, parsed: object) -> None:
    assert parse_partial(text) == parsed


def test_preview_keeps_known_fields_and_trims_a_dangling_citation() -> None:
    text = (
        '{"headline": "标题[S1]", "extra": "不认识的字段", "highlights": ["要点 [S1,S2]", ""], '
        '"sections": [{"title": "栏目", "paragraphs": ["正文[S3]"]}, "不是对象"], '
        '"lead": "导语写到一半[S2][S'
    )

    assert preview(text) == {
        "headline": "标题[S1]",
        "lead": "导语写到一半[S2]",
        "highlights": ["要点[S1][S2]"],
        "sections": [{"title": "栏目", "kicker": "", "paragraphs": ["正文[S3]"]}],
        "watch": [],
    }
    assert preview("还没有输出 JSON") is None
    assert preview('["数组不是稿件"]') is None


# ---------------------------------------------------------------- 模板撰写


def _template_dossier(scope: Scope, kind: EditionKind, count: int) -> tuple[Any, str]:
    period = DAY if kind is DAILY else WEEK
    if scope.kind is ScopeKind.ALL:
        rotation, label = (
            ("weibo", "github", "sina-finance", "zhihu", "v2ex", "wallstreetcn"),
            "全网",
        )
    elif scope.kind is ScopeKind.CATEGORY:
        rotation, label = ("github", "v2ex", "hackernews"), "技术"
    else:
        rotation, label = ("weibo",), "微博"
    titles = [
        "某地发布 2026 年第 3 季度数据，涨幅达 12.5%",
        "【独家】一个标题很长很长的事件，长到需要截断才能放进标题和要点里面，后面还有很多字",
        "GPT-4o 与 iPhone17 的讨论",
    ]
    stories = [
        candidate(
            titles[i] if i < len(titles) else f"第{i}件事的标题",
            rotation[i % len(rotation)],
            *((rotation[(i + 1) % len(rotation)],) if i % 4 == 0 and len(rotation) > 1 else ()),
            score=100.0 - i,
            heat=95 - i,
            rank=i % 9 + 1,
            first_seen=period.start + timedelta(hours=i),
        )
        for i in range(count)
    ]
    return dossier(stories, scope=scope, scope_label=label, period=period), label


_SCOPES = [Scope.all(), Scope(ScopeKind.CATEGORY, "tech"), Scope(ScopeKind.SOURCE, "weibo")]
_TEMPLATE_CASES = [
    pytest.param(scope, kind, count, id=f"{scope.key}-{kind}-{count}")
    for scope in _SCOPES
    for kind in EditionKind
    for count in (1, 3, 12, 45)
]


@pytest.mark.parametrize(("scope", "kind", "count"), _TEMPLATE_CASES)
def test_template_output_passes_review(scope: Scope, kind: EditionKind, count: int) -> None:
    material, label = _template_dossier(scope, kind, count)

    draft = compose_template(material)
    outcome = review(payload_of(draft), refs=material.refs, facts=render_dossier(material, TZ))

    assert outcome.errors == [], [str(p) for p in outcome.errors]
    assert draft.refs[0] == "S1"  # 导语讲热度最高的那件
    assert label in draft.lead
    assert set(draft.refs) <= material.refs
    assert all(not citations(section.kicker) for section in draft.sections)


def test_template_groups_sections_by_category_or_platform() -> None:
    everything, _ = _template_dossier(Scope.all(), DAILY, 12)
    assert [s.title for s in compose_template(everything).sections] == [
        "综合热点",
        "技术社区",
        "金融市场",
    ]
    tech, _ = _template_dossier(Scope(ScopeKind.CATEGORY, "tech"), DAILY, 12)
    assert [s.title for s in compose_template(tech).sections] == ["GitHub", "V2EX", "Hacker News"]
    # 每栏至多四件，两件一段
    assert all(len(s.refs) <= 4 and len(s.paragraphs) <= 2 for s in compose_template(tech).sections)


# ---------------------------------------------------------------- 刊期


LEASE = timedelta(minutes=3)
REPORT = ReportInfo(pages=4, size=400_000, layout="a4-1")


def make_edition() -> Edition:
    return Edition.request(
        id=next_id(),
        scope=Scope.all(),
        scope_label="全网",
        period=DAY,
        revision=1,
        now=NOW,
    )


def make_manuscript() -> Manuscript:
    return Manuscript(
        draft=draft_of(draft_payload()),
        writer=Writer.MODEL,
        model="scripted-model",
        prompt_version="test",
        usage=Usage().add(prompt_tokens=10, completion_tokens=5, duration_ms=7),
        notes=("提醒",),
    )


def test_edition_goes_from_queued_through_running_to_published() -> None:
    edition = make_edition()
    assert (edition.status, edition.attempts, edition.active) == (EditionStatus.QUEUED, 0, True)
    assert edition.claimable(NOW)

    edition.claim(NOW, LEASE)
    assert (edition.status, edition.attempts) == (EditionStatus.RUNNING, 1)
    assert (edition.lease_until, edition.started_at) == (NOW + LEASE, NOW)
    assert not edition.claimable(NOW + LEASE - timedelta(seconds=1))

    material, manuscript = sample_dossier(5), make_manuscript()
    done = NOW + timedelta(minutes=1)
    edition.publish(done, material, manuscript, REPORT)

    assert (edition.status, edition.active, edition.finished_at) == (
        EditionStatus.PUBLISHED,
        False,
        done,
    )
    assert edition.lease_until is None
    assert (edition.cutoff, edition.final) == (material.cutoff, material.final)
    assert (edition.materials, edition.stats) == (material.materials, material.stats)
    assert edition.report == REPORT  # 稿件和排好的报告一起定下来
    assert (edition.draft, edition.writer, edition.usage, edition.notes) == (
        manuscript.draft,
        Writer.MODEL,
        manuscript.usage,
        ("提醒",),
    )
    # 发表后不可变：不能再领取、发表、判失败或放回队列
    assert not edition.claimable(NOW + timedelta(days=1))
    with pytest.raises(EditionStateError):
        edition.claim(NOW + timedelta(days=1), LEASE)
    with pytest.raises(EditionStateError):
        edition.publish(done, material, manuscript, REPORT)
    with pytest.raises(EditionStateError):
        edition.fail(done, "迟到的失败")
    with pytest.raises(EditionStateError):
        edition.release(done, "迟到的意外")


def test_an_expired_lease_makes_the_edition_claimable_again() -> None:
    edition = make_edition()
    edition.claim(NOW, LEASE)
    with pytest.raises(EditionStateError):
        edition.claim(NOW + timedelta(minutes=1), LEASE)  # 租期之内，别人领不走

    later = NOW + LEASE
    assert edition.claimable(later)
    edition.claim(later, LEASE)

    assert (edition.attempts, edition.lease_until) == (2, later + LEASE)
    assert edition.started_at == NOW  # 记的是第一次开始的时刻


def test_claiming_after_max_attempts_fails_the_edition() -> None:
    edition = make_edition()
    moment = NOW
    for _ in range(MAX_ATTEMPTS):
        edition.claim(moment, LEASE)
        moment += LEASE  # 每次都没跑完就崩溃了

    edition.claim(moment, LEASE)

    assert (edition.status, edition.attempts) == (EditionStatus.FAILED, MAX_ATTEMPTS)
    assert edition.error is not None
    assert str(MAX_ATTEMPTS) in edition.error
    assert (edition.finished_at, edition.lease_until) == (moment, None)


def test_release_requeues_until_attempts_run_out() -> None:
    edition = make_edition()
    for attempt in range(1, MAX_ATTEMPTS):
        edition.claim(NOW, LEASE)
        edition.release(NOW, f"第 {attempt} 次出错")
        assert (edition.status, edition.attempts, edition.lease_until) == (
            EditionStatus.QUEUED,
            attempt,
            None,
        )
        assert edition.error == f"第 {attempt} 次出错"
        assert edition.claimable(NOW)

    edition.claim(NOW, LEASE)
    edition.release(NOW, "最后一次也出错")

    assert (edition.status, edition.error) == (EditionStatus.FAILED, "最后一次也出错")
    with pytest.raises(EditionStateError):
        edition.release(NOW, "再放回去")


def test_wrong_state_transitions_are_refused() -> None:
    queued = make_edition()
    with pytest.raises(EditionStateError):
        queued.publish(NOW, sample_dossier(3), make_manuscript(), REPORT)  # 没被领取不能发表
    with pytest.raises(EditionStateError):
        queued.release(NOW, "没在运行")

    queued.fail(NOW, "这段时间没有数据")  # 排队中的可以直接判失败
    assert queued.status is EditionStatus.FAILED
    with pytest.raises(EditionStateError):
        queued.fail(NOW, "又失败一次")
    assert not queued.claimable(NOW)


def test_usage_accumulates_calls_and_tokens() -> None:
    usage = Usage().add(prompt_tokens=100, completion_tokens=20, duration_ms=300)
    usage = usage.add(prompt_tokens=None, completion_tokens=5, duration_ms=50)
    assert usage == Usage(calls=2, prompt_tokens=100, completion_tokens=25, duration_ms=350)
