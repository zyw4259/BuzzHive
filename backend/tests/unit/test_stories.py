"""事件聚合与统一热度的测试：比对规则、聚类、倒数排名融合，以及「列出事件」用例。

比对规则的正反例取自 2026-12-12 真实抓到的标题。
"""

import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from buzzhive.content.application.list_stories import ListStories
from buzzhive.content.application.ports import (
    BoardEntry,
    BoardView,
    FeedInfo,
    SearchHit,
    TimelineBucket,
)
from buzzhive.content.domain.stories import (
    REFERENCE,
    STREAM_WEIGHT,
    Fingerprint,
    cluster,
    fused_score,
    heat,
    match_key,
    position_score,
    same_story,
)

T0 = datetime(2026, 12, 12, 3, 15, tzinfo=UTC)


def fp(title: str, source: str = "a", url: str | None = None) -> Fingerprint:
    return Fingerprint.of(
        source=source, title=title, canonical_url=url or f"https://{source}.test/{title}"
    )


# ---------------------------------------------------------------- 比对


def test_match_key_ignores_punctuation_width_case_and_emoji() -> None:
    assert match_key("官方通报“旅客衣服被高铁车门夹住”") == "官方通报旅客衣服被高铁车门夹住"
    assert match_key("ＧＰＴ－６.３ Astra 🔥") == "gpt63astra"


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 只差标点：SimHash 完全相同
        ("官方通报“旅客衣服被高铁车门夹住”", "官方通报旅客衣服被高铁车门夹住"),
        (
            "生态环境部：稳步落实碳排放双控制度，着力提升碳市场活力",
            "生态环境部：稳步落实碳排放双控制度 着力提升碳市场活力",
        ),
        # 只差一个字：SimHash 距离 8，靠包含度
        ("1.5亿养老金账户 为什么大多躺平了", "1.5亿个养老金账户为什么大多躺平了"),
        # 一句短的、一句长的
        (
            "捷克内务部遭网络攻击，多个政务系统预防性下线",
            "捷克内务部11日说，其网络系统10日遭到攻击，多个政务系统预防性下线。（新华社）",
        ),
    ],
)
def test_same_story_across_sources(left: str, right: str) -> None:
    assert same_story(fp(left, "baidu"), fp(right, "toutiao"))
    assert same_story(fp(right, "toutiao"), fp(left, "baidu"))  # 与顺序无关


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 同一家机构的两条不同观点：只有开头相同
        ("中信证券：聚变行情再起 关注国内招标及海外催化", "中信证券：对于美股科技股持谨慎的观点"),
        # 措辞很像，但是两件事
        ("美联储宣布降息25个基点", "日本央行宣布降息25个基点"),
        # 英文字母的二元组很常见，包含度在 0.5 到 0.7 之间就会误配
        (
            "Infisical/infisical",
            "Wall Street Week | Why Law Firms Fail, Beef Economics, Resilient Holiday Spending",
        ),
        # 太短，没法判断
        ("热", "热"),
    ],
)
def test_different_stories_are_kept_apart(left: str, right: str) -> None:
    assert not same_story(fp(left, "sina"), fp(right, "eastmoney"))


def test_same_link_across_sources_is_the_same_story() -> None:
    repo = "https://github.com/zed-industries/gpui"
    assert same_story(fp("Show HN: GPUI", "hackernews", repo), fp("zed/gpui", "github", repo))


def test_same_source_never_merges_even_with_the_same_link_or_title() -> None:
    # 有的快讯站给所有条目同一个链接
    page = "https://kuaixun.eastmoney.com/7_24.html"
    assert not same_story(fp("一条快讯", "eastmoney", page), fp("另一条快讯", "eastmoney", page))
    assert not same_story(
        fp("同一句话的两条快讯", "eastmoney"), fp("同一句话的两条快讯", "eastmoney")
    )


# ---------------------------------------------------------------- 聚类


def test_cluster_keeps_one_item_on_two_boards_together() -> None:
    groups = cluster(
        [
            ("repo", fp("mksglu/context-mode", "github")),
            ("repo", fp("mksglu/context-mode", "github")),
        ]
    )
    assert groups == [[0, 1]]


@given(
    st.lists(
        st.tuples(
            st.integers(0, 9),
            st.sampled_from("abc"),
            st.sampled_from(
                [
                    "快讯：全市公园免费开放",
                    "全市公园免费开放",
                    "今年全市公园免费开放",
                    "北方大风气温降低",
                    "南方大风气温降低",
                    "另一个完全不同的标题",
                    "热",
                ]
            ),
            st.integers(0, 6),
        ),
        max_size=30,
    )
)
def test_indexed_cluster_matches_exhaustive_greedy_search(
    raw: list[tuple[int, str, str, int]],
) -> None:
    items = [(key, fp(title, source, str(url))) for key, source, title, url in raw]
    expected: list[list[int]] = []
    seen: dict[int, int] = {}
    for i, (key, fingerprint) in enumerate(items):
        if key not in seen:
            seen[key] = next(
                (
                    n
                    for n, group in enumerate(expected)
                    if any(same_story(fingerprint, items[j][1]) for j in group)
                ),
                len(expected),
            )
            if seen[key] == len(expected):
                expected.append([])
        expected[seen[key]].append(i)
    assert cluster(items) == expected


def test_cluster_joins_the_earliest_matching_story_and_never_bridges_two() -> None:
    title = "华为今年营收有望首次突破万亿元，昇腾发货量已超百万"
    items = [
        ("a", fp(title, "wallstreetcn")),
        ("b", fp("完全无关的另一件事情在这里发生了", "weibo")),
        ("c", fp(title, "sina")),
        ("d", fp(title, "eastmoney")),
    ]
    assert cluster(items) == [[0, 2, 3], [1]]


def test_an_item_like_two_stories_joins_only_the_first() -> None:
    first = "马来西亚总理拒绝配合美国卡中国脖子"
    second = "大伯想给85岁父亲找老伴遭红娘婉拒"
    shared = "https://news.test/shared"
    items = [
        ("a", fp(first, "baidu")),
        ("b", fp(second, "weibo", shared)),
        ("c", fp(first, "toutiao", shared)),  # 标题像第一个事件，链接与第二个事件相同
    ]
    assert cluster(items) == [[0, 2], [1]]


titles = st.sampled_from(
    [
        "官方通报旅客衣服被高铁车门夹住",
        "官方通报“旅客衣服被高铁车门夹住”",
        "1.5亿养老金账户 为什么大多躺平了",
        "网友喊话茶百道下架苹果糖",
        "GPT-6.3 Astra",
        "热",
    ]
)


@given(
    st.lists(
        st.tuples(st.integers(0, 6), titles, st.sampled_from(["weibo", "baidu", "github"])),
        max_size=25,
    )
)
def test_cluster_puts_every_item_in_exactly_one_story(raw: list[tuple[int, str, str]]) -> None:
    items = [(key, fp(title, source)) for key, title, source in raw]
    groups = cluster(items)
    assert sorted(i for group in groups for i in group) == list(range(len(items)))
    assert all(group for group in groups)
    assert [group[0] for group in groups] == sorted(group[0] for group in groups)  # 按建立先后
    # 同一个条目总在同一个事件里
    story_of = {i: n for n, group in enumerate(groups) for i in group}
    for i, (key, _) in enumerate(items):
        for j, (other, _) in enumerate(items):
            if key == other:
                assert story_of[i] == story_of[j]


# ---------------------------------------------------------------- 热度


def test_position_scores_follow_the_design() -> None:
    assert position_score(1) == pytest.approx(1 / 11)
    assert position_score(None, weight=STREAM_WEIGHT) == pytest.approx(0.6 / 25)
    assert position_score(None, important=True, weight=STREAM_WEIGHT) == pytest.approx(0.6 / 13)


def test_fused_score_counts_each_source_once() -> None:
    # GitHub 日榜第 1、周榜第 3：只取第 1；再加上 Hacker News 第 2
    scores = [("github", 1 / 11), ("github", 1 / 13), ("hackernews", 1 / 12)]
    assert fused_score(scores) == pytest.approx(1 / 11 + 1 / 12)


def test_heat_is_100_for_three_number_ones_and_capped() -> None:
    assert heat(REFERENCE) == 100
    assert heat(3 * REFERENCE) == 100
    assert heat(1 / 11) == 33
    assert heat(0) == 0


@given(st.lists(st.tuples(st.sampled_from("abcde"), st.floats(0, 1)), max_size=12), st.floats(0, 1))
def test_another_source_never_lowers_the_score(
    scores: list[tuple[str, float]], extra: float
) -> None:
    assert fused_score([*scores, ("new-source", extra)]) >= fused_score(scores)
    assert 0 <= heat(fused_score(scores)) <= 100


# ---------------------------------------------------------------- 用例：列出事件


def feed(slug: str, source: str, category: str, kind: str = "ranking") -> FeedInfo:
    return FeedInfo(
        id=UUID(int=zlib.crc32(slug.encode())),
        slug=slug,
        name=slug,
        kind=kind,
        item_type="hot_topic",
        source_slug=source,
        source_name=source,
        source_homepage=f"https://{source}.test",
        category=category,
        heat_label=None,
    )


def entry(
    item: int, title: str, rank: int | None, *, seen: int = 0, extra: dict[str, Any] | None = None
) -> BoardEntry:
    url = f"https://example.test/{item}"
    return BoardEntry(
        item_id=UUID(int=item),
        rank=rank,
        previous_rank=None,
        title=title,
        url=url,
        canonical_url=url,
        heat=None,
        excerpt=None,
        author=None,
        published_at=None,
        first_seen_at=T0 - timedelta(minutes=seen),
        best_rank=rank,
        extra=extra or {},
    )


def board(info: FeedInfo, *entries: BoardEntry) -> BoardView:
    return BoardView(
        feed=info,
        captured_at=T0 if info.kind == "ranking" else None,
        previous_captured_at=None,
        next_captured_at=None,
        entries=list(entries),
    )


@dataclass
class FakeBoards:
    """只实现 wall 的榜单查询，记下被要了哪个时刻。"""

    views: list[BoardView]
    asked: list[tuple[datetime | None, int]] = field(
        default_factory=list[tuple[datetime | None, int]]
    )

    async def wall(self, *, at: datetime | None = None, limit: int = 10) -> list[BoardView]:
        self.asked.append((at, limit))
        return self.views

    async def board(
        self, feed_slug: str, *, at: datetime | None = None, limit: int = 50
    ) -> BoardView | None:
        raise NotImplementedError

    async def timeline(
        self, *, since: datetime, bucket: timedelta, feed_slug: str | None = None
    ) -> list[TimelineBucket] | None:
        raise NotImplementedError

    async def search(self, query: str, *, limit: int = 30) -> list[SearchHit]:
        raise NotImplementedError


TRAIN = "官方通报旅客衣服被高铁车门夹住"
HUAWEI = "华为今年营收有望首次突破万亿元，昇腾发货量已超百万"

WALL = [
    board(feed("github-daily", "github", "tech"), entry(1, "mksglu/context-mode", 1, seen=120)),
    board(
        feed("github-weekly", "github", "tech"),
        entry(7, "magnitudedev/magnitude", 1, seen=600),
        entry(1, "mksglu/context-mode", 3, seen=120),  # 和日榜上的是同一个条目
    ),
    board(
        feed("wallstreetcn", "wallstreetcn", "finance", "stream"),
        entry(5, HUAWEI, None, seen=50, extra={"important": True}),
    ),
    board(feed("sina", "sina", "finance", "stream"), entry(6, HUAWEI, None, seen=70)),
    board(
        feed("weibo", "weibo", "general"),
        entry(2, "网友喊话茶百道下架苹果糖", 1, seen=5),
        entry(3, TRAIN, 2, seen=30),
        entry(8, HUAWEI, 9, seen=10),  # 同一件事也上了微博：跨领域
    ),
    board(feed("baidu", "baidu", "general"), entry(4, f"“{TRAIN}”", 4, seen=20)),
]


async def test_stories_merge_across_platforms_and_rank_by_fused_score() -> None:
    boards = FakeBoards(WALL)
    result = await ListStories(boards).execute(at=T0)

    assert result is not None
    assert boards.asked == [(T0, 20)]  # 每个榜单取前 20 条
    titles = [story.members[0].entry.title for story in result.stories]
    assert titles == [
        TRAIN,  # 微博第 2 + 百度第 4
        HUAWEI,  # 微博第 9 + 两条快讯（一条「重要」）
        "网友喊话茶百道下架苹果糖",  # 以下三条都是某个榜单的第 1，同分时上榜晚的在前
        "mksglu/context-mode",
        "magnitudedev/magnitude",
    ]

    train = result.stories[0]
    assert train.sources == 2
    assert train.score == pytest.approx(1 / 12 + 1 / 14)
    assert train.heat == round(100 * (1 / 12 + 1 / 14) / REFERENCE)
    assert train.id == UUID(int=3)  # 成员里最小的条目 ID
    assert train.first_seen_at == T0 - timedelta(minutes=30)
    assert [(m.feed.slug, m.entry.rank) for m in train.members] == [("weibo", 2), ("baidu", 4)]

    huawei = result.stories[1]
    assert huawei.sources == 3
    assert huawei.score == pytest.approx(1 / 19 + 0.6 / 13 + 0.6 / 25)
    assert [m.feed.slug for m in huawei.members] == ["weibo", "wallstreetcn", "sina"]

    repo = result.stories[3]
    assert repo.sources == 1
    assert [m.feed.slug for m in repo.members] == ["github-daily", "github-weekly"]
    assert repo.score == pytest.approx(1 / 11)  # 同一平台的两个榜单只算一次

    assert result.total == 5
    assert result.counts == {"tech": 2, "finance": 1, "general": 3}
    assert [info.slug for info in result.feeds] == [view.feed.slug for view in WALL]


async def test_a_category_keeps_only_its_own_part_of_each_story() -> None:
    result = await ListStories(FakeBoards(WALL)).execute(category="finance")

    assert result is not None
    assert [story.members[0].entry.title for story in result.stories] == [HUAWEI]
    huawei = result.stories[0]
    assert huawei.sources == 2  # 微博那一条属于综合，不算在金融里
    assert huawei.score == pytest.approx(0.6 / 13 + 0.6 / 25)
    assert result.total == 5  # 合计与各领域的数目不受筛选影响
    assert result.counts["general"] == 3
    assert [info.slug for info in result.feeds] == ["wallstreetcn", "sina"]


async def test_unknown_category_and_empty_wall() -> None:
    assert await ListStories(FakeBoards(WALL)).execute(category="sports") is None

    empty = await ListStories(FakeBoards([board(feed("weibo", "weibo", "general"))])).execute()
    assert empty is not None
    assert (empty.stories, empty.total, empty.counts) == ([], 0, {"general": 0})
