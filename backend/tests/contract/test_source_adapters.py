"""数据源适配器的契约测试。

每个 Feed 都有一份录制下来的真实响应（tests/fixtures/cassettes/）。测试用它回放，
走与生产环境完全相同的取数与校验路径，断言适配器仍能把它解析成合格的条目。

对方接口改版后，重新录制（buzzhive record）并让这些测试重新通过，就是修复适配器的流程。
"""

from datetime import timedelta
from pathlib import Path

import pytest

from buzzhive.ingestion.adapters.catalog import YamlCatalog
from buzzhive.ingestion.adapters.http.cassette import CassetteStore, ReplayHttpGateway
from buzzhive.ingestion.adapters.sources.registry import builtin_registry
from buzzhive.ingestion.application.catalog_usecases import PreviewFeed
from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.feed import FeedDef
from buzzhive.shared.clock import SystemClock
from buzzhive.shared.types import FeedKind

CASSETTES = Path(__file__).parent.parent / "fixtures" / "cassettes"
CATALOG = YamlCatalog.builtin()
FEEDS: list[FeedDef] = [feed for source in CATALOG.sources() for feed in source.feeds]


async def replay(slug: str) -> list[RawEntry]:
    preview = PreviewFeed(
        catalog=CATALOG,
        registry=builtin_registry(),
        gateway=ReplayHttpGateway(CassetteStore(CASSETTES)),
        clock=SystemClock(),
    )
    return (await preview.execute(slug)).entries


@pytest.mark.parametrize("feed", FEEDS, ids=lambda feed: feed.slug)
def test_every_feed_has_a_cassette(feed: FeedDef) -> None:
    assert CassetteStore(CASSETTES).exists(feed.slug), (
        f"缺少 {feed.slug} 的录像，运行：uv run buzzhive record {feed.slug}"
    )


@pytest.mark.parametrize("feed", FEEDS, ids=lambda feed: feed.slug)
async def test_adapter_parses_recorded_response(feed: FeedDef) -> None:
    entries = await replay(feed.slug)

    assert len(entries) >= feed.min_entries
    ids = [entry.external_id for entry in entries]
    assert len(ids) == len(set(ids)), "external_id 必须唯一"
    for entry in entries:
        assert entry.title == entry.title.strip() != ""
        assert entry.url.startswith("https://")
        assert "<" not in entry.title, "标题里不应残留 HTML 标签"
        if entry.excerpt is not None:
            assert 0 < len(entry.excerpt) <= 500
        if entry.published_at is not None:
            assert entry.published_at.utcoffset() is not None

    if feed.kind is FeedKind.RANKING:
        assert [entry.rank for entry in entries] == list(range(1, len(entries) + 1))
    else:
        assert all(entry.rank is None for entry in entries)
        assert all(entry.published_at is not None for entry in entries), "流型条目应带发布时间"


# ---------------------------------------------------------------- 各数据源特有的约定


async def test_github_trending_extracts_repository_facts() -> None:
    entries = await replay("github-trending-daily")
    for entry in entries:
        owner, _, repo = entry.external_id.partition("/")
        assert owner
        assert repo
        assert entry.url == f"https://github.com/{entry.external_id}"
        assert entry.extra["period"] == "daily"
        assert entry.extra["stars"] > 0
    assert sum(1 for e in entries if e.heat is not None) >= len(entries) * 0.8  # 区间新增 star 数
    assert sum(1 for e in entries if e.excerpt) >= len(entries) * 0.5  # 仓库说明


async def test_hackernews_keeps_discussion_link_and_score() -> None:
    for entry in await replay("hackernews-top"):
        assert entry.extra["discussion_url"].startswith("https://news.ycombinator.com/item?id=")
        assert entry.heat is not None
        assert entry.published_at is not None


async def test_linuxdo_daily_sections_are_ranked_independently() -> None:
    sections = [f for f in FEEDS if f.slug.startswith("linuxdo-") and f.config.get("section")]
    assert len(sections) == 12
    for section in sections:
        entries = await replay(section.slug)
        assert len(entries) <= 10
        assert all(e.url.startswith("https://linux.do/t/") for e in entries)

    develop = await replay("linuxdo-develop")
    assert len(develop) == 10
    assert all("开发调优" in e.extra["tags"] for e in develop)
    assert len(await replay("linuxdo-top-daily")) > 10


async def test_weibo_skips_ads_and_builds_search_links() -> None:
    entries = await replay("weibo-hot")
    # 话题类热搜的查询词带 #（编码为 %23），普通热搜词不带；两种都直接采用平台给出的查询词
    assert all(len(entry.url) > len("https://s.weibo.com/weibo?q=") for entry in entries)
    assert all(entry.url.startswith("https://s.weibo.com/weibo?q=") for entry in entries)
    assert any("q=%23" in entry.url for entry in entries)
    assert sum(1 for e in entries if e.heat) >= len(entries) * 0.9
    assert "is_ad" not in str([dict(e.extra) for e in entries])


async def test_zhihu_parses_chinese_heat_units() -> None:
    entries = await replay("zhihu-hot")
    assert all(e.url.startswith("https://www.zhihu.com/question/") for e in entries)
    assert max(e.heat or 0 for e in entries) >= 1_000_000  # "xxx 万热度" 换算成了数字


async def test_baidu_excludes_pinned_entry() -> None:
    entries = await replay("baidu-hot")
    assert len(entries) == 50
    assert entries[0].rank == 1


async def test_finance_flashes_have_titles_and_recent_timestamps() -> None:
    for slug in ("sina-finance-live", "wallstreetcn-live", "eastmoney-live"):
        entries = await replay(slug)
        newest = max(e.published_at for e in entries if e.published_at)
        oldest = min(e.published_at for e in entries if e.published_at)
        assert newest - oldest < timedelta(days=2), f"{slug} 的时间跨度异常"
        assert all(len(e.title) <= 80 for e in entries)


async def test_bloomberg_rss_carries_summary_only() -> None:
    entries = await replay("bloomberg-markets")
    assert all(e.url.startswith("https://www.bloomberg.com/") for e in entries)
    assert sum(1 for e in entries if e.excerpt) >= len(entries) * 0.8
