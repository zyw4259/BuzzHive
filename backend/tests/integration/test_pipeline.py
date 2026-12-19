"""集成测试：真实的 PostgreSQL + 迁移脚本 + 仓储 + 发件箱，HTTP 用录像或脚本替代。

覆盖设计文档里对采集链路的各项承诺：写入即去重、事件不丢、重复投递无害、
榜单可回看、内容不变则放慢、单个数据源故障被隔离。
"""

import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from buzzhive.entrypoints.api import create_app
from buzzhive.entrypoints.worker import Worker
from buzzhive.ingestion.adapters.catalog import YamlCatalog
from buzzhive.ingestion.adapters.http.cassette import CassetteStore
from buzzhive.ingestion.domain.errors import SourceUnavailable
from buzzhive.ingestion.domain.feed import FetchOutcome
from tests.conftest import CASSETTES, T0, TestApp

pytestmark = pytest.mark.integration
FEEDS = [feed for source in YamlCatalog.builtin().sources() for feed in source.feeds]
FEED_COUNT = len(FEEDS)


# ---------------------------------------------------------------- 目录同步


async def test_sync_catalog_is_idempotent(app: TestApp) -> None:
    feeds = await app.scalar("SELECT count(*) FROM feeds")
    assert feeds == FEED_COUNT  # 夹具里已经同步过一次

    result = await app.container.feeds.sync.execute()

    assert (result.feeds_created, result.feeds_updated, result.feeds_retired) == (0, FEED_COUNT, 0)
    assert await app.scalar("SELECT count(*) FROM feeds") == FEED_COUNT
    assert await app.scalar("SELECT count(*) FROM sources") == 15


async def test_sync_catalog_staggers_first_runs_and_keeps_operator_switch(app: TestApp) -> None:
    distinct = await app.scalar("SELECT count(DISTINCT next_run_at) FROM feeds")
    assert distinct == FEED_COUNT  # 首次抓取时间彼此错开，不会同时打出所有请求

    await app.execute("UPDATE feeds SET enabled = false WHERE slug = 'weibo-hot'")
    await app.container.feeds.sync.execute()
    assert await app.scalar("SELECT enabled FROM feeds WHERE slug = 'weibo-hot'") is False


# ---------------------------------------------------------------- 端到端


async def test_all_feeds_flow_from_fetch_to_board(app: TestApp) -> None:
    """用录像把全部 Feed 抓一遍：抓取 → 发件箱 → 入库 → 可查询。"""
    statuses = await app.container.feeds.status.list_status()
    counts: dict[str, int] = {}
    for status in statuses:
        report = await app.fetch(status.slug, deliver=False)
        assert report.outcome is FetchOutcome.CHANGED, f"{status.slug}: {report.error}"
        counts[status.slug] = report.entry_count

    pending = await app.scalar("SELECT count(*) FROM outbox_events WHERE dispatched_at IS NULL")
    assert pending == FEED_COUNT
    await app.container.relay.drain()
    assert await app.scalar("SELECT count(*) FROM outbox_events WHERE dispatched_at IS NULL") == 0

    for status in statuses:
        view = await app.container.content.boards.board(status.slug, limit=100)
        assert view is not None
        assert len(view.entries) == counts[status.slug], status.slug
        if status.kind == "ranking":
            assert view.captured_at == T0
            assert [e.rank for e in view.entries] == list(range(1, len(view.entries) + 1))
        else:
            times = [e.published_at for e in view.entries if e.published_at]
            assert times == sorted(times, reverse=True)  # 流型按发布时间倒序


async def test_same_repo_on_two_boards_is_stored_once(app: TestApp) -> None:
    """条目归属于数据源而不是 Feed：同一仓库同时在日榜和周榜，只存一份。"""
    # 让周榜返回与日榜相同的页面，保证两个榜单的仓库完全重合
    daily_page = CassetteStore(CASSETTES).load("github-trending-daily").interactions[0].body
    app.gateway.bodies["github-trending-weekly"] = daily_page
    await app.fetch("github-trending-daily")
    await app.fetch("github-trending-weekly")

    entries = await app.scalar(
        "SELECT count(*) FROM feed_entries fe JOIN feeds f ON f.id = fe.feed_id "
        "WHERE f.slug LIKE 'github-trending-%'"
    )
    items = await app.scalar(
        "SELECT count(*) FROM items i JOIN sources s ON s.id = i.source_id WHERE s.slug = 'github'"
    )
    shared = await app.scalar(
        "SELECT count(*) FROM (SELECT item_id FROM feed_entries GROUP BY item_id "
        "HAVING count(*) > 1) t"
    )
    assert isinstance(entries, int)
    assert isinstance(items, int)
    assert isinstance(shared, int)
    assert items == shared == 15
    assert entries == 30


# ---------------------------------------------------------------- 可靠性


async def test_redelivered_event_has_no_effect(app: TestApp) -> None:
    """至少一次投递 + 幂等消费 = 恰好一次的效果。"""
    await app.fetch("weibo-hot")

    async def counts() -> tuple[object, ...]:
        return (
            await app.scalar("SELECT count(*) FROM items"),
            await app.scalar("SELECT count(*) FROM feed_entries"),
            await app.scalar("SELECT count(*) FROM rank_snapshots"),
            await app.scalar("SELECT count(*) FROM processed_events"),
            await app.scalar("SELECT count(*) FROM outbox_events"),
        )

    before = await counts()
    assert before[0] == 50

    # 模拟人工回放已投递的历史事件，现有内容和后续事件都不应重复写入。
    await app.execute("UPDATE outbox_events SET dispatched_at = NULL")
    redelivered = await app.container.relay.drain()

    assert redelivered == 2  # FeedFetched 与它引出的 ItemsIngested
    assert await counts() == before


async def test_handler_failure_is_retried_later_and_blocks_nothing(app: TestApp) -> None:
    """订阅方处理失败：事件留在发件箱里退避重试，其余事件照常投递。"""
    await app.fetch("weibo-hot", deliver=False)
    await app.fetch("zhihu-hot", deliver=False)
    # 让微博那条事件必然处理失败：把它指向一个不存在的数据源，入库时会违反外键约束
    await app.execute(
        "UPDATE outbox_events SET payload = jsonb_set(payload, '{source_id}', "
        "'\"00000000-0000-0000-0000-000000000000\"') WHERE payload->>'feed_slug' = 'weibo-hot'"
    )

    delivered = await app.container.relay.drain()

    assert delivered == 2  # 知乎的 FeedFetched 及其 ItemsIngested
    pending = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE dispatched_at IS NULL AND attempts = 1"
    )
    assert pending == 1
    assert "ForeignKeyViolation" in str(
        await app.scalar("SELECT last_error FROM outbox_events WHERE attempts = 1")
    )
    # 失败的那次处理整体回滚，没有留下半截数据
    assert await app.scalar("SELECT count(*) FROM processed_events") == 1
    view = await app.container.content.boards.board("zhihu-hot")
    assert view is not None
    assert len(view.entries) == 30


async def test_unchanged_board_writes_no_snapshot_and_slows_down(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    first = await app.fetch("v2ex-hot")
    app.clock.advance(timedelta(minutes=30))
    second = await app.fetch("v2ex-hot")

    assert (first.outcome, second.outcome) == (FetchOutcome.CHANGED, FetchOutcome.UNCHANGED)
    assert await app.scalar("SELECT count(DISTINCT captured_at) FROM rank_snapshots") == 1
    # 基准周期 30 分钟，内容没变，下次间隔拉长到 45 分钟
    assert second.next_run_at == T0 + timedelta(minutes=30 + 45)
    # 在榜时间照常延续
    assert await app.scalar("SELECT min(last_seen_at) FROM feed_entries") == T0 + timedelta(
        minutes=30
    )
    assert await app.scalar("SELECT min(first_seen_at) FROM feed_entries") == T0


async def test_parse_drift_is_recorded_and_ingests_nothing(app: TestApp) -> None:
    app.gateway.set_v2ex_board("只有一条")  # 少于 min_entries = 3

    report = await app.fetch("v2ex-hot")

    assert report.outcome is FetchOutcome.DRIFT
    assert await app.scalar("SELECT count(*) FROM items") == 0
    assert await app.scalar("SELECT outcome FROM fetch_runs") == "drift"


async def test_failing_source_opens_breaker_and_is_isolated(app: TestApp) -> None:
    app.gateway.failures["v2ex-hot"] = SourceUnavailable("HTTP 503（共尝试 3 次）")

    for attempt in range(5):
        if attempt:
            app.clock.advance(timedelta(minutes=31))
        report = await app.fetch("v2ex-hot")
        assert report.outcome is FetchOutcome.FAILED

    assert await app.scalar("SELECT breaker_state FROM feeds WHERE slug = 'v2ex-hot'") == "open"
    assert await app.scalar("SELECT consecutive_failures FROM feeds WHERE slug = 'v2ex-hot'") == 5
    degraded = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE event_type = 'ingestion.feed_degraded'"
    )
    assert degraded == 1

    # 熔断期间调度器不会再领取它，其他 Feed 不受影响
    claimed = await app.container.feeds.claim.execute(limit=50)
    assert "v2ex-hot" not in {c.slug for c in claimed}
    assert len(claimed) == FEED_COUNT - 1
    assert (await app.fetch("csdn-hot")).outcome is FetchOutcome.CHANGED

    # 冷却结束后放行一次探测；数据源恢复，熔断器闭合
    del app.gateway.failures["v2ex-hot"]
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    app.clock.advance(timedelta(minutes=30))
    assert "v2ex-hot" in {c.slug for c in await app.container.feeds.claim.execute(limit=50)}
    assert (await app.fetch("v2ex-hot")).outcome is FetchOutcome.CHANGED
    assert await app.scalar("SELECT breaker_state FROM feeds WHERE slug = 'v2ex-hot'") == "closed"


# ---------------------------------------------------------------- 调度


async def test_concurrent_schedulers_never_claim_the_same_feed(app: TestApp) -> None:
    app.clock.advance(timedelta(minutes=1))  # 所有 Feed 都已到期

    batches = await asyncio.gather(*(app.container.feeds.claim.execute(limit=8) for _ in range(4)))

    claimed = [c.slug for batch in batches for c in batch]
    assert len(claimed) == len(set(claimed)) == FEED_COUNT


async def test_claimed_feed_is_released_after_lease_if_worker_dies(app: TestApp) -> None:
    app.clock.advance(timedelta(minutes=1))
    assert len(await app.container.feeds.claim.execute(limit=50)) == FEED_COUNT
    assert await app.container.feeds.claim.execute(limit=50) == []  # 租期内不会重复领取

    # 工作进程领取后崩溃、没有回写结果：租期（5 分钟）过后可以被重新领取
    app.clock.advance(timedelta(minutes=6))
    assert len(await app.container.feeds.claim.execute(limit=50)) == FEED_COUNT


async def test_disabled_feed_is_not_scheduled(app: TestApp) -> None:
    await app.execute("UPDATE feeds SET enabled = false WHERE slug = 'weibo-hot'")
    app.clock.advance(timedelta(minutes=1))
    claimed = await app.container.feeds.claim.execute(limit=50)
    assert "weibo-hot" not in {c.slug for c in claimed}


# ---------------------------------------------------------------- 时光机


async def test_time_machine_returns_the_board_as_it_was(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # T0

    app.clock.advance(timedelta(hours=1))
    app.gateway.set_v2ex_board("丁", "甲", "丙")  # 丁空降第一，乙掉榜
    await app.fetch("v2ex-hot")  # T0 + 1h

    async def titles(at: object = None) -> list[str]:
        view = await app.container.content.boards.board("v2ex-hot", at=at)  # pyright: ignore[reportArgumentType]
        assert view is not None
        return [entry.title for entry in view.entries]

    assert await titles(T0 - timedelta(minutes=1)) == []
    assert await titles(T0) == ["甲", "乙", "丙"]
    assert await titles(T0 + timedelta(minutes=59)) == ["甲", "乙", "丙"]
    assert await titles(T0 + timedelta(hours=1)) == ["丁", "甲", "丙"]
    assert await titles(T0 + timedelta(days=1)) == ["丁", "甲", "丙"]

    # 在榜记录：甲首次上榜在 T0，最高到过第 1；丁首次上榜在一小时后
    view = await app.container.content.boards.board("v2ex-hot", at=T0 + timedelta(hours=1))
    assert view is not None
    by_title = {entry.title: entry for entry in view.entries}
    assert by_title["甲"].first_seen_at == T0
    assert by_title["甲"].best_rank == 1
    assert by_title["甲"].rank == 2
    assert by_title["丁"].first_seen_at == T0 + timedelta(hours=1)
    assert await app.scalar("SELECT count(*) FROM items") == 4  # 乙掉榜后仍保留在库里


async def test_board_reports_rank_changes_and_neighbouring_snapshots(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # T0
    app.clock.advance(timedelta(hours=1))
    app.gateway.set_v2ex_board("丁", "甲", "丙")
    await app.fetch("v2ex-hot")  # T0 + 1h
    app.clock.advance(timedelta(hours=1))
    app.gateway.set_v2ex_board("甲", "丁", "丙")
    await app.fetch("v2ex-hot")  # T0 + 2h

    middle = await app.container.content.boards.board("v2ex-hot", at=T0 + timedelta(minutes=90))
    assert middle is not None
    assert middle.captured_at == T0 + timedelta(hours=1)
    assert middle.previous_captured_at == T0
    assert middle.next_captured_at == T0 + timedelta(hours=2)
    # 丁是新上榜的；甲从第 1 掉到第 2；丙没动
    assert [(e.title, e.rank, e.previous_rank) for e in middle.entries] == [
        ("丁", 1, None),
        ("甲", 2, 1),
        ("丙", 3, 3),
    ]

    first = await app.container.content.boards.board("v2ex-hot", at=T0)
    assert first is not None
    assert (first.previous_captured_at, first.next_captured_at) == (None, T0 + timedelta(hours=1))
    assert all(entry.previous_rank is None for entry in first.entries)

    latest = await app.container.content.boards.board("v2ex-hot")
    assert latest is not None
    assert latest.next_captured_at is None
    assert [(e.title, e.previous_rank) for e in latest.entries] == [("甲", 2), ("丁", 1), ("丙", 3)]


async def test_linuxdo_section_snapshots_include_empty_days_and_stay_off_main_board(
    app: TestApp,
) -> None:
    slug = "linuxdo-develop"
    step = timedelta(hours=1)
    assert (await app.fetch(slug)).entry_count == 10
    app.clock.advance(step)
    app.gateway.bodies[slug] = '<rss version="2.0"><channel><title>日榜</title></channel></rss>'
    assert (await app.fetch(slug)).outcome is FetchOutcome.CHANGED
    app.clock.advance(step)
    assert (await app.fetch(slug)).outcome is FetchOutcome.UNCHANGED
    app.clock.advance(step)
    del app.gateway.bodies[slug]
    assert (await app.fetch(slug)).entry_count == 10

    boards = app.container.content.boards
    first = await boards.board(slug, at=T0)
    empty = await boards.board(slug, at=T0 + 2 * step)
    latest = await boards.board(slug)
    assert first is not None
    assert first.next_captured_at == T0 + step
    assert empty is not None
    assert empty.entries == []
    assert empty.captured_at == T0 + step
    assert (empty.previous_captured_at, empty.next_captured_at) == (T0, T0 + 3 * step)
    assert latest is not None
    assert latest.previous_captured_at == T0 + step
    assert latest.entries[0].previous_rank is None
    changes = await boards.timeline(since=T0, bucket=step, feed_slug=slug)
    assert changes is not None
    assert [b.at for b in changes] == [T0, T0 + step, T0 + 3 * step]
    assert await boards.timeline(since=T0, bucket=step) == []
    stories = await app.container.content.stories.execute()
    assert stories is not None
    assert stories.total == 0
    assert [f.slug for f in stories.feeds if f.source_slug == "linuxdo"] == ["linuxdo-top-daily"]


async def test_wall_shows_platform_boards_in_catalog_order(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")
    await app.fetch("sina-finance-live")

    wall = await app.container.content.boards.wall(limit=2)

    assert [view.feed.slug for view in wall] == [
        f.slug for f in FEEDS if not f.config.get("section")
    ]
    assert wall[0].feed.slug == "github-trending-daily"  # 与目录文件里的顺序一致
    by_slug = {view.feed.slug: view for view in wall}

    v2ex = by_slug["v2ex-hot"]
    assert [entry.title for entry in v2ex.entries] == ["甲", "乙"]  # 每个榜单只取前 limit 条
    assert v2ex.captured_at == T0
    assert (v2ex.feed.category, v2ex.feed.source_name, v2ex.feed.heat_label) == (
        "tech",
        "V2EX",
        "回复",
    )
    assert v2ex.entries[0].heat == 3.0

    stream = by_slug["sina-finance-live"]
    assert len(stream.entries) == 2
    assert stream.captured_at is None  # 流型没有快照
    assert stream.feed.heat_label is None

    assert by_slug["weibo-hot"].entries == []  # 还没抓过的榜单照样列出，只是没有条目

    before = await app.container.content.boards.wall(at=T0 - timedelta(minutes=1))
    assert all(view.entries == [] for view in before)


async def test_timeline_counts_changes_per_bucket(app: TestApp) -> None:
    ten_minutes = timedelta(minutes=10)
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # T0：一次变化

    app.clock.advance(timedelta(hours=1))
    app.gateway.set_v2ex_board("丁", "甲", "丙")
    await app.fetch("v2ex-hot")  # T0 + 1h：v2ex 变化
    await app.fetch("sina-finance-live")  # T0 + 1h：流型出现新条目，也算变化

    app.clock.advance(timedelta(minutes=30))
    await app.fetch("v2ex-hot")  # 内容没变：不产生快照，时间线上不应出现

    since = T0 - timedelta(hours=1)
    everything = await app.container.content.boards.timeline(since=since, bucket=ten_minutes)
    assert everything is not None
    assert [(b.at, b.feeds, b.changes) for b in everything] == [
        (T0, 1, 1),
        (T0 + timedelta(hours=1), 2, 2),
    ]
    flashes = await app.scalar(
        "SELECT count(*) FROM feed_entries fe JOIN feeds f ON f.id = fe.feed_id "
        "WHERE f.slug = 'sina-finance-live'"
    )
    # 新上榜条目数：T0 是甲乙丙三条；一小时后是丁，加上流型抓到的全部快讯
    assert [b.new_items for b in everything] == [3, 1 + flashes]  # pyright: ignore[reportOperatorIssue]

    only_v2ex = await app.container.content.boards.timeline(
        since=since, bucket=ten_minutes, feed_slug="v2ex-hot"
    )
    assert only_v2ex is not None
    assert [(b.at, b.feeds, b.new_items) for b in only_v2ex] == [
        (T0, 1, 3),
        (T0 + timedelta(hours=1), 1, 1),
    ]

    # 桶更大时，落在同一个桶里的变化合并计数
    coarse = await app.container.content.boards.timeline(since=since, bucket=timedelta(hours=6))
    assert coarse is not None
    assert [(b.feeds, b.changes) for b in coarse] == [(2, 3)]

    unknown = await app.container.content.boards.timeline(
        since=since, bucket=ten_minutes, feed_slug="x"
    )
    assert unknown is None


async def test_search_matches_title_or_excerpt_literally(app: TestApp) -> None:
    app.gateway.set_v2ex_board("降价 50% 的显卡", "Python_3 新特性", "普通标题")
    await app.fetch("v2ex-hot")

    async def titles(query: str) -> set[str]:
        return {hit.title for hit in await app.container.content.boards.search(query)}

    assert await titles("显卡") == {"降价 50% 的显卡"}
    assert await titles("python") == {"Python_3 新特性"}  # 不区分大小写
    # % 和 _ 按字面匹配，不当通配符
    assert await titles("%") == {"降价 50% 的显卡"}
    assert await titles("_") == {"Python_3 新特性"}
    assert await titles("的正文") == {"降价 50% 的显卡", "Python_3 新特性", "普通标题"}  # 摘要也查
    assert await titles("没有这个词") == set()

    hit = (await app.container.content.boards.search("显卡"))[0]
    assert (hit.feed_slug, hit.source_name, hit.best_rank) == ("v2ex-hot", "V2EX", 1)
    assert hit.first_seen_at == T0


async def test_search_returns_each_item_once_even_if_on_several_boards(app: TestApp) -> None:
    # 让周榜回放日榜的页面：同一批仓库同时在两个榜上
    daily_page = CassetteStore(CASSETTES).load("github-trending-daily").interactions[0].body
    app.gateway.bodies["github-trending-weekly"] = daily_page
    await app.fetch("github-trending-daily")
    await app.fetch("github-trending-weekly")

    hits = await app.container.content.boards.search("/", limit=100)

    assert len(hits) > 0
    assert len(hits) == len({hit.item_id for hit in hits})


# ---------------------------------------------------------------- HTTP 接口


async def test_http_api(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    transport = httpx.ASGITransport(app=create_app(app.container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/healthz")).json() == {"status": "ok"}

        feeds = (await client.get("/api/v1/feeds")).json()
        assert len(feeds) == FEED_COUNT
        assert {f["slug"]: f["section"] for f in feeds if f["section"]} == {
            f.slug: f.config["section"] for f in FEEDS if "section" in f.config
        }
        assert {feed["category"] for feed in feeds} == {"tech", "finance", "general"}
        assert feeds[0]["slug"] == "github-trending-daily"  # 与目录文件里的顺序一致

        run = await client.post("/api/v1/admin/feeds/v2ex-hot/run")
        assert run.status_code == 200
        assert run.json()["outcome"] == "changed"

        board = (await client.get("/api/v1/feeds/v2ex-hot/board")).json()
        assert [entry["title"] for entry in board["entries"]] == ["甲", "乙", "丙"]
        assert board["entries"][0]["rank"] == 1
        assert board["entries"][0]["previous_rank"] is None
        assert board["feed"]["name"] == "V2EX 最热主题"
        assert board["feed"]["source_homepage"] == "https://www.v2ex.com"
        assert board["previous_captured_at"] is None

        past = await client.get(
            "/api/v1/feeds/v2ex-hot/board", params={"at": "2026-12-11T00:00:00+00:00"}
        )
        assert past.json()["entries"] == []

        runs = (await client.get("/api/v1/feeds/v2ex-hot/runs")).json()
        assert [r["outcome"] for r in runs] == ["changed"]

        assert (await client.get("/api/v1/feeds/nope/board")).status_code == 404
        assert (await client.post("/api/v1/admin/feeds/nope/run")).status_code == 404
        naive = await client.get("/api/v1/feeds/v2ex-hot/board", params={"at": "2026-12-11T08:00"})
        assert naive.status_code == 422


async def test_http_api_wall_timeline_and_search(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")
    transport = httpx.ASGITransport(app=create_app(app.container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        wall = (await client.get("/api/v1/wall", params={"limit": 2})).json()
        assert wall["at"] == "2026-12-11T08:00:00Z"  # 没给 at：服务器当前时间
        assert len(wall["boards"]) == 16
        v2ex = next(b for b in wall["boards"] if b["feed"]["slug"] == "v2ex-hot")
        assert [entry["title"] for entry in v2ex["entries"]] == ["甲", "乙"]

        earlier = await client.get("/api/v1/wall", params={"at": "2026-12-11T07:00:00+00:00"})
        assert earlier.json()["at"] == "2026-12-11T07:00:00Z"
        assert all(b["entries"] == [] for b in earlier.json()["boards"])
        naive = await client.get("/api/v1/wall", params={"at": "2026-12-11T07:00"})
        assert naive.status_code == 422

        timeline = (
            await client.get("/api/v1/timeline", params={"hours": 6, "bucket_minutes": 30})
        ).json()
        assert timeline["since"] == "2026-12-11T02:00:00Z"
        assert timeline["until"] == "2026-12-11T08:00:00Z"
        assert timeline["bucket_seconds"] == 1800
        assert timeline["buckets"] == [
            {"at": "2026-12-11T08:00:00Z", "feeds": 1, "changes": 1, "new_items": 3}
        ]

        one = await client.get("/api/v1/timeline", params={"feed": "weibo-hot"})
        assert one.json()["buckets"] == []
        assert (await client.get("/api/v1/timeline", params={"feed": "nope"})).status_code == 404
        too_many = await client.get("/api/v1/timeline", params={"hours": 720, "bucket_minutes": 1})
        assert too_many.status_code == 422

        hits = (await client.get("/api/v1/search", params={"q": " 甲 "})).json()
        assert [(hit["title"], hit["feed_slug"]) for hit in hits] == [("甲", "v2ex-hot")]
        assert (await client.get("/api/v1/search", params={"q": "   "})).json() == []
        assert (await client.get("/api/v1/search")).status_code == 422


async def test_http_api_stories_merges_one_story_across_platforms(app: TestApp) -> None:
    await app.fetch("hackernews-top")
    top = await app.container.content.boards.board("hackernews-top", limit=1)
    assert top is not None
    assert top.entries
    title = top.entries[0].title
    app.gateway.set_v2ex_board("甲", title, "丙")  # V2EX 第 2 说的就是 Hacker News 第 1 的那件事
    await app.fetch("v2ex-hot")

    transport = httpx.ASGITransport(app=create_app(app.container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = (await client.get("/api/v1/stories")).json()
        assert body["at"] == "2026-12-11T08:00:00Z"
        assert body["category"] is None
        first = body["stories"][0]
        assert first["sources"] == 2
        assert [(m["feed_slug"], m["rank"]) for m in first["members"]] == [
            ("hackernews-top", 1),
            ("v2ex-hot", 2),
        ]
        assert first["heat"] == round(100 * (1 / 11 + 1 / 12) / (3 / 11))
        assert all(story["sources"] == 1 for story in body["stories"][1:])
        # 每条在榜的条目恰好属于一个事件
        member_ids = [m["item_id"] for story in body["stories"] for m in story["members"]]
        assert len(member_ids) == len(set(member_ids))
        assert len(body["stories"]) == body["total"] == body["counts"]["tech"]
        assert body["counts"]["finance"] == body["counts"]["general"] == 0
        assert {feed["slug"] for feed in body["feeds"]} >= {"hackernews-top", "v2ex-hot"}

        finance = (await client.get("/api/v1/stories", params={"category": "finance"})).json()
        assert finance["stories"] == []
        assert {feed["category"] for feed in finance["feeds"]} == {"finance"}
        bad = await client.get("/api/v1/stories", params={"category": "sports"})
        assert bad.status_code == 422

        earlier = await client.get("/api/v1/stories", params={"at": "2026-12-11T07:00:00+00:00"})
        assert earlier.json()["stories"] == []
        naive = await client.get("/api/v1/stories", params={"at": "2026-12-11T07:00"})
        assert naive.status_code == 422


async def test_rolling_boards_have_distinct_windows_and_snapshot_mode(app: TestApp) -> None:
    # T0 是当地 16 点，当前时刻为两天后 16:01。24 小时窗口必须包含前一晚。
    for delta, titles in [(0, "甲乙丙"), (27, "丁戊己"), (21, "庚辛壬")]:
        app.clock.advance(timedelta(hours=delta))
        app.gateway.set_v2ex_board(*titles)
        await app.fetch("v2ex-hot")
    app.clock.advance(timedelta(minutes=1))
    transport = httpx.ASGITransport(app=create_app(app.container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        url = "/api/v1/stories"
        feed = "/api/v1/feeds/v2ex-hot/board"
        for hours, expected in [(6, "庚辛壬"), (24, "丁戊己庚辛壬"), (168, "甲乙丙丁戊己庚辛壬")]:
            body = (await client.get(url, params={"hours": hours})).json()
            assert body["total"] == body["counts"]["tech"] == len(expected)
            assert {s["members"][0]["title"] for s in body["stories"]} == set(expected)
            scores = [s["score"] for s in body["stories"]]
            assert scores == sorted(scores, reverse=True)
            assert all(s["hours"] == 0 and s["peak_heat"] for s in body["stories"])
            board = (await client.get(feed, params={"hours": hours})).json()
            assert {e["title"] for e in board["entries"]} == set(expected)
            assert [e["rank"] for e in board["entries"]] == list(range(1, len(expected) + 1))
            assert board["captured_at"] is None
        assert (await client.get(url)).json()["total"] == 3
        past = (await client.get(url, params={"at": T0.isoformat()})).json()
        assert [s["members"][0]["title"] for s in past["stories"]] == list("甲乙丙")
        for path in (url, feed):
            for params in ({"hours": 12}, {"hours": 6, "at": T0.isoformat()}):
                assert (await client.get(path, params=params)).status_code == 422
        assert (await client.get(url, params={"hours": 6, "category": "bad"})).status_code == 422
        assert (await client.get("/api/v1/feeds/bad/board?hours=6")).status_code == 404
        newest = (await client.get(url, params={"hours": 24, "order": "new", "limit": 3})).json()
        assert newest["total"] == 6
        assert {s["members"][0]["title"] for s in newest["stories"]} == set("庚辛壬")
        # 跨过窗口边界后应重新计算，不得永远用第一次的结果。
        app.clock.advance(timedelta(hours=6))
        assert (await client.get(url, params={"hours": 6})).json()["total"] == 0


async def test_rolling_board_merges_then_counts_and_limits(app: TestApp) -> None:
    await app.fetch("weibo-hot")
    weibo = await app.container.content.boards.board("weibo-hot")
    assert weibo is not None
    title = weibo.entries[0].title
    app.gateway.set_v2ex_board("甲", title, "乙")
    await app.fetch("v2ex-hot")
    app.clock.advance(timedelta(minutes=30))
    await app.fetch("v2ex-hot")
    app.clock.advance(timedelta(minutes=1))
    transport = httpx.ASGITransport(app=create_app(app.container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        url = "/api/v1/stories?hours=6&limit=1"
        merged = (await client.get(url)).json()
        [top] = merged["stories"]
        assert top["sources"] == 2
        assert merged["multi_source"] == 1
        assert top["hours"] == 0.5
        assert merged["total"] == len(weibo.entries) + 2
        tech = (await client.get(url + "&category=tech")).json()
        assert tech["counts"] == merged["counts"]
        assert tech["counts"]["tech"] == 3
        assert tech["multi_source"] == 0
        assert tech["stories"][0]["score"] < top["score"]
        assert tech["stories"][0]["members"][0]["feed_slug"] == "v2ex-hot"


async def test_api_also_serves_the_built_web_app(app: TestApp, tmp_path: Path) -> None:
    site = tmp_path / "dist"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text("<!doctype html><title>BuzzHive</title>", encoding="utf-8")
    (site / "assets" / "app-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("不该被读到", encoding="utf-8")

    transport = httpx.ASGITransport(app=create_app(app.container, web_dir=site))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        home = await client.get("/")
        assert "BuzzHive" in home.text
        assert home.headers["cache-control"] == "no-cache"

        # 浏览器端路由的地址：没有对应文件，返回同一个页面
        assert "BuzzHive" in (await client.get("/feeds/weibo-hot")).text

        script = await client.get("/assets/app-abc123.js")
        assert script.text == "console.log(1)"
        assert "immutable" in script.headers["cache-control"]

        # 要一个不存在的文件是 404，不拿网页来充数
        assert (await client.get("/assets/gone-000000.js")).status_code == 404

        # 不能借相对路径读到目录以外的文件
        escaped = await client.get("/..%2Fsecret.txt")
        assert escaped.status_code == 404
        assert "不该被读到" not in escaped.text

        # 接口照常工作；不存在的接口仍然是 404，而不是返回网页
        assert (await client.get("/healthz")).json() == {"status": "ok"}
        assert len((await client.get("/api/v1/feeds")).json()) == FEED_COUNT
        assert (await client.get("/api/v1/nope")).status_code == 404


# ---------------------------------------------------------------- 工作进程


async def test_worker_schedules_all_due_feeds_and_stops_cleanly(app: TestApp) -> None:
    """常驻进程的完整循环：按到期表领取 → 并发抓取 → 中继入库 → 收到停止信号后退出。"""
    app.clock.advance(timedelta(minutes=1))  # 所有 Feed 都已到期
    app.container.settings.scheduler_tick_seconds = 0.05
    app.container.settings.outbox_poll_seconds = 0.05
    worker = Worker(app.container)

    async def stop_when_done() -> None:
        async with asyncio.timeout(30):
            # 这里观察的是数据库里的结果，没有可等待的事件，只能轮询
            # 空榜也应投递成功，但不产生 feed_entries。
            while await app.scalar("SELECT count(*) FROM processed_events") != FEED_COUNT:  # noqa: ASYNC110
                await asyncio.sleep(0.05)
        worker.stop()

    await asyncio.gather(worker.run(), stop_when_done())

    # 每个 Feed 恰好抓了一次：领取后 next_run_at 已推后，不会在同一轮里被重复调度
    assert await app.scalar("SELECT count(*) FROM fetch_runs") == FEED_COUNT
    assert await app.scalar("SELECT count(*) FROM fetch_runs WHERE outcome <> 'changed'") == 0
    assert await app.scalar("SELECT count(*) FROM outbox_events WHERE dispatched_at IS NULL") == 0
