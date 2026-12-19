"""集成测试：AI 解读（设计文档 6.5 节）。真实的 PostgreSQL + 迁移脚本 + 仓储，模型按脚本作答。

覆盖：窗口内的取材（最高位次、开窗时的那份快照）、请求 → 领取 → 生成 → 发表的整条流水线、
同一期不重复生成与修订号、拒绝的各种原因、租期与栅栏、失败重试、周报引用日报、排版与
报告的存取、报架，以及 HTTP 接口与 SSE 进度推送。排版引擎在这里是替身，
真的版面由 tests/contract/test_report_renderer.py 去测。
"""

import argparse
import asyncio
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from buzzhive.content.adapters.persistence.windows import SqlWindowQuery
from buzzhive.content.application.window_stories import ListWindowStories
from buzzhive.editorial.adapters.persistence.repositories import SqlEditorialUnitOfWork
from buzzhive.editorial.application.prompts import PROMPT_VERSION
from buzzhive.editorial.application.request_edition import RequestEdition
from buzzhive.editorial.domain.draft import citations
from buzzhive.editorial.domain.edition import (
    MAX_ATTEMPTS,
    Edition,
    EditionStatus,
    Usage,
    Writer,
)
from buzzhive.editorial.domain.errors import ModelNotConfigured, RequestRefused, TypesettingError
from buzzhive.editorial.domain.material import material_limit
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope
from buzzhive.entrypoints.api import create_app
from buzzhive.entrypoints.cli import cmd_brief
from buzzhive.ingestion.domain.feed import FetchOutcome
from tests.conftest import T0, TestApp
from tests.editorial_support import TZ, answer, draft_of, draft_payload

pytestmark = pytest.mark.integration

DAILY, WEEKLY = EditionKind.DAILY, EditionKind.WEEKLY
TODAY = "2026-12-11"  # T0 是当地 2026-12-11 16:00，这一天还没结束
ASKED = T0 + timedelta(minutes=1)  # ingest() 之后的时刻
THIS_WEEK = "2026-W50"
H = timedelta(hours=1)
LEASE = timedelta(minutes=3)
# 三个领域各一个：综合（微博）、技术（Hacker News）、金融（华尔街见闻快讯）
FEW = ("weibo-hot", "hackernews-top", "wallstreetcn-live")
MANY = (
    "weibo-hot",
    "zhihu-hot",
    "baidu-hot",
    "hackernews-top",
    "github-trending-daily",
    "v2ex-hot",
    "wallstreetcn-live",
    "sina-finance-live",
)


# ---------------------------------------------------------------- 小工具


def day(key: str) -> Period:
    return Period.parse(DAILY, key, TZ)


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=TZ)  # pyright: ignore[reportArgumentType]


def set_clock(app: TestApp, moment: datetime) -> None:
    app.clock.advance(moment - app.clock.now())


async def ingest(app: TestApp, slugs: tuple[str, ...] = FEW) -> None:
    """在 T0 抓取这些 Feed，然后让时钟走一分钟：读者总是在抓取之后才点「生成」。

    素材窗口是 [档期起点, 现在)，与抓取同一时刻提出的请求看不到这一刻才入库的条目。
    """
    for slug in slugs:
        await app.fetch(slug)
    app.clock.advance(timedelta(minutes=1))


async def request(
    app: TestApp, scope: str = "all", kind: EditionKind = DAILY, period: str = TODAY
) -> Edition:
    return await app.container.editorial.request.execute(
        scope_key=scope, kind=kind, period_key=period
    )


async def claim(app: TestApp) -> Edition:
    claimed = await app.container.editorial.claim.execute()
    assert claimed is not None, "队列里没有可以领取的刊期"
    return claimed


async def stored(app: TestApp, edition_id: UUID) -> Edition:
    edition = await app.container.editorial.editions.get(edition_id)
    assert edition is not None
    return edition


async def generate(
    app: TestApp, scope: str = "all", kind: EditionKind = DAILY, period: str = TODAY
) -> Edition:
    """请求、领取、跑完流水线，返回库里的那一版。"""
    requested = await request(app, scope, kind, period)
    claimed = await claim(app)
    assert claimed.id == requested.id
    await app.container.editorial.run.execute(claimed)
    return await stored(app, requested.id)


def parse_sse(text: str) -> list[tuple[str, Any]]:
    """把 SSE 响应拆成（事件名，数据）的列表，忽略注释行（心跳）。"""
    events: list[tuple[str, Any]] = []
    for block in text.split("\n\n"):
        lines = [line for line in block.splitlines() if line and not line.startswith(":")]
        if lines:
            fields = dict(line.split(": ", 1) for line in lines)
            events.append((fields["event"], json.loads(fields["data"])))
    return events


# ---------------------------------------------------------------- 取材：窗口内的条目


async def test_window_scan_covers_the_day_containing_t0_and_respects_scope(app: TestApp) -> None:
    await ingest(app, ("weibo-hot", "hackernews-top", "sina-finance-live"))
    windows = SqlWindowQuery(app.engine)
    today, yesterday = day(TODAY), day("2026-12-10")

    scan = await windows.scan(start=today.start, end=today.end)

    assert len(scan.feeds) == 16  # 范围内全部主榜 Feed，不含板块分榜
    assert scan.snapshots == 2  # 两个榜单各一份快照；快讯没有快照
    for slug in ("weibo-hot", "hackernews-top"):
        board = await app.container.content.boards.board(slug, limit=100)
        assert board is not None
        expected = {(entry.item_id, entry.rank) for entry in board.entries}
        assert {(e.item_id, e.best_rank) for e in scan.entries if e.feed.slug == slug} == expected
    flashes = [e for e in scan.entries if e.feed.slug == "sina-finance-live"]
    assert flashes
    assert all(e.best_rank is None for e in flashes)
    assert all(e.seen_from == e.seen_to == T0 for e in scan.entries)

    assert (await windows.scan(start=yesterday.start, end=yesterday.end)).entries == []
    assert await windows.coverage([(yesterday.start, yesterday.end), (today.start, today.end)]) == [
        0,
        len(scan.entries),
    ]

    finance = await windows.scan(start=today.start, end=today.end, category="finance")
    assert {e.feed.category for e in finance.entries} == {"finance"}
    assert {f.category for f in finance.feeds} == {"finance"}
    weibo = await windows.scan(start=today.start, end=today.end, source="weibo")
    assert {e.feed.slug for e in weibo.entries} == {"weibo-hot"}
    assert [f.slug for f in weibo.feeds] == ["weibo-hot"]
    hackernews = sum(1 for e in scan.entries if e.feed.slug == "hackernews-top")
    assert await windows.coverage([(today.start, today.end)], category="tech") == [hackernews]
    assert await windows.coverage([(today.start, today.end)], source="zhihu") == [0]


async def test_best_rank_is_the_best_within_the_window_not_of_all_time(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # T0：11 日下午
    app.clock.advance(H)
    app.gateway.set_v2ex_board("丁", "甲", "乙")
    await app.fetch("v2ex-hot")  # T0 + 1h
    app.clock.advance(8 * H)
    app.gateway.set_v2ex_board("乙", "甲", "丙")
    await app.fetch("v2ex-hot")  # T0 + 9h：已经是当地 12 日 01:00，乙这时才排到第 1

    windows = SqlWindowQuery(app.engine)
    today = day(TODAY)
    scan = await windows.scan(start=today.start, end=today.end, source="v2ex")

    by_title = {e.title: e for e in scan.entries}
    assert {title: e.best_rank for title, e in by_title.items()} == {
        "甲": 1,
        "乙": 2,  # 历史最高是第 1，但那是在这一天之后
        "丙": 3,
        "丁": 1,
    }
    assert scan.snapshots == 2
    assert by_title["丁"].seen_from == T0 + H
    # V2EX 基准周期 30 分钟，采集中断后最多外推 2 小时，不能一直补到零点。
    assert by_title["乙"].seen_to == T0 + 3 * H
    best_ever = await app.scalar(
        "SELECT fe.best_rank FROM feed_entries fe JOIN items i ON i.id = fe.item_id "
        "WHERE i.title = '乙'"
    )
    assert best_ever == 1

    digest = await ListWindowStories(windows).execute(
        start=today.start, end=today.end, source="v2ex"
    )
    assert digest.entries == 4
    assert {s.members[0].entry.title: s.members[0].entry.best_rank for s in digest.stories} == {
        "甲": 1,
        "乙": 2,
        "丙": 3,
        "丁": 1,
    }


async def test_the_board_at_the_window_start_counts_as_part_of_the_window(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # T0：甲第 1
    app.clock.advance(H)
    app.gateway.set_v2ex_board("乙", "丙", "甲")
    await app.fetch("v2ex-hot")  # T0 + 1h：甲掉到第 3。这是 12 日零点之前的最后一份快照
    for _ in range(7):  # 未变化的成功抓取也要续上有效期
        app.clock.advance(H)
        await app.fetch("v2ex-hot")
    app.clock.advance(H)
    unchanged = await app.fetch("v2ex-hot")  # 12 日 01:00：榜单没变，只续上在榜时间，不写快照
    assert unchanged.outcome is FetchOutcome.UNCHANGED

    windows = SqlWindowQuery(app.engine)
    tomorrow = day("2026-12-12")
    scan = await windows.scan(start=tomorrow.start, end=tomorrow.end, source="v2ex")

    # 12 日窗口里一份快照都没有，位次取自开窗那一刻的榜单，而不是历史最高
    assert scan.snapshots == 0
    assert {e.title: e.best_rank for e in scan.entries} == {"乙": 1, "丙": 2, "甲": 3}
    assert all((e.seen_from, e.seen_to) == (tomorrow.start, T0 + 9 * H) for e in scan.entries)
    assert await windows.coverage([(tomorrow.start, tomorrow.end)], source="v2ex") == [3]

    digest = await ListWindowStories(windows).execute(
        start=tomorrow.start, end=tomorrow.end, source="v2ex"
    )
    assert [s.members[0].entry.title for s in digest.stories] == ["乙", "丙", "甲"]
    assert all(s.hours == pytest.approx(1.0) for s in digest.stories)


async def test_a_stale_opening_does_not_fill_a_gap_before_unchanged_fetch(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")
    app.clock.advance(9 * H)
    await app.fetch("v2ex-hot")
    tomorrow = day("2026-12-12")
    scan = await SqlWindowQuery(app.engine).scan(start=tomorrow.start, end=tomorrow.end)
    assert len(scan.entries) == 3
    assert all(e.seen_from == T0 + 9 * H and e.present_seconds == 0 for e in scan.entries)


async def test_midnight_replacement_and_disjoint_stays_are_clipped_per_span(app: TestApp) -> None:
    tomorrow = day("2026-12-12")
    for hour, titles in [
        (-1, "甲乙丙"),
        (0, "乙甲丙"),
        (1, "乙丙丁"),
        (9, "乙丙甲"),
        (10, "乙丙甲"),
    ]:
        set_clock(app, tomorrow.start + hour * H)
        app.gateway.set_v2ex_board(*titles)
        await app.fetch("v2ex-hot")

    scan = await SqlWindowQuery(app.engine).scan(start=tomorrow.start, end=tomorrow.end)
    item = next(e for e in scan.entries if e.title == "甲")
    assert item.best_rank == 2  # 昨晚的第一名在零点失效
    assert item.present_seconds == 7200  # 00:00–01:00 和 09:00–10:00
    assert item.seen_to == tomorrow.start + 10 * H


async def test_an_item_absent_for_the_whole_window_is_not_part_of_it(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # 11 日：甲第 1
    app.clock.advance(H)
    app.gateway.set_v2ex_board("丁", "戊", "己")
    await app.fetch("v2ex-hot")  # 11 日：甲乙丙全部掉榜
    app.clock.advance(timedelta(days=2))
    app.gateway.set_v2ex_board("甲", "戊", "己")
    await app.fetch("v2ex-hot")  # 13 日：甲回到榜上

    twelfth = day("2026-12-12")
    scan = await SqlWindowQuery(app.engine).scan(
        start=twelfth.start, end=twelfth.end, source="v2ex"
    )

    # 12 日一整天榜上是丁戊己（开窗时的快照），之后才变成甲戊己；丁在 13 日之前掉榜的时刻未知
    assert "甲" not in {e.title for e in scan.entries}


# ---------------------------------------------------------------- 流水线


async def test_an_edition_is_requested_claimed_written_and_published(app: TestApp) -> None:
    await ingest(app, MANY)
    app.model.script(answer(headline="今日的几件大事"))

    requested = await request(app)
    assert (requested.status, requested.revision) == (EditionStatus.QUEUED, 1)
    assert requested.scope_label == "全网"
    claimed = await claim(app)
    assert (claimed.id, claimed.status, claimed.attempts) == (
        requested.id,
        EditionStatus.RUNNING,
        1,
    )
    await app.container.editorial.run.execute(claimed)

    edition = await app.container.editorial.editions.find("all", DAILY, TODAY)
    assert edition is not None
    assert edition.id == requested.id
    assert edition.status is EditionStatus.PUBLISHED
    assert (edition.writer, edition.model, edition.prompt_version) == (
        Writer.MODEL,
        "scripted-model",
        PROMPT_VERSION,
    )
    assert edition.draft == draft_of(draft_payload(headline="今日的几件大事"))
    assert edition.notes == ()
    assert edition.usage == Usage(
        calls=1, prompt_tokens=1200, completion_tokens=300, duration_ms=40
    )
    # 档期还没结束：素材截至生成的那一刻，这一版是「未定稿」
    assert (edition.final, edition.cutoff, edition.finished_at) == (False, ASKED, ASKED)

    # 素材：编号连续，每件都带着各平台的原标题与链接（取自库里，不取自模型）
    materials = edition.materials
    assert len(materials) == material_limit(Scope.all(), DAILY)
    assert [m.ref for m in materials] == [f"S{i}" for i in range(1, len(materials) + 1)]
    assert all(m.story.appearances for m in materials)
    assert all(a.url.startswith("http") and a.title for m in materials for a in m.story.appearances)
    assert {m.story.lead.category for m in materials} == {"general", "tech", "finance"}
    scores = [m.story.score for m in materials]
    assert len(set(scores)) > 1

    stats = edition.stats
    assert stats is not None
    assert stats.selected == len(materials)
    assert (stats.feeds, stats.sources, stats.snapshots) == (15, len(MANY), 6)
    assert stats.multi_source <= stats.stories
    assert sum(count for _, count in stats.rhythm) + stats.carried == stats.stories
    assert stats.bucket_seconds == 3600
    assert sum(t.selected for t in stats.by_source) >= stats.selected
    assert {t.source_slug for t in stats.by_source} == {
        "weibo",
        "zhihu",
        "baidu",
        "hackernews",
        "github",
        "v2ex",
        "wallstreetcn",
        "sina-finance",
    }

    # 给模型的材料里列着每一件素材
    [messages] = app.model.calls
    assert all(f"[{m.ref}]" in messages[1].content for m in materials)

    # 发表时在同一个事务里登记了领域事件
    event = await app.scalar(
        "SELECT payload FROM outbox_events WHERE event_type = 'editorial.edition_published'"
    )
    assert isinstance(event, dict)
    published: dict[str, Any] = event  # pyright: ignore[reportUnknownVariableType]
    assert {key: published[key] for key in ("scope", "kind", "period_key", "revision")} == {
        "scope": "all",
        "kind": "daily",
        "period_key": TODAY,
        "revision": 1,
    }
    assert (published["edition_id"], published["headline"], published["final"]) == (
        str(edition.id),
        "今日的几件大事",
        False,
    )

    # 进度：各步的读数都写在这一行上
    progress = await app.container.editorial.editions.progress(edition.id)
    assert progress is not None
    assert progress.status == "published"
    assert progress.seq > 0
    steps = progress.progress["steps"]
    assert {"gather", "cluster", "select", "write", "review"} <= set(steps)
    assert steps["gather"]["entries"] == stats.entries
    assert steps["cluster"]["stories"] == stats.stories
    assert steps["select"]["selected"] == len(materials)
    assert (steps["write"]["writer"], steps["write"]["calls"]) == ("model", 1)
    assert (steps["review"]["errors"], steps["review"]["citations"]) == (0, 3)
    assert progress.progress["preview"]["headline"] == "今日的几件大事"


async def test_without_a_model_the_edition_is_written_by_the_template(app: TestApp) -> None:
    await ingest(app)
    app.model.script(ModelNotConfigured("没有配置模型"))

    edition = await generate(app)

    assert edition.status is EditionStatus.PUBLISHED
    assert (edition.writer, edition.model) == (Writer.TEMPLATE, None)
    assert edition.usage == Usage()
    assert "没有配置模型" in edition.notes[0]
    draft = edition.draft
    assert draft is not None
    assert {s.title for s in draft.sections} <= {"综合热点", "技术社区", "金融市场"}
    # 模板写的这一版同样句句带编号，编号都在素材里
    refs = {m.ref for m in edition.materials}
    cited = [draft.lead, *draft.highlights, *(p for s in draft.sections for p in s.paragraphs)]
    assert all(citations(text) and set(citations(text)) <= refs for text in cited)
    progress = await app.container.editorial.editions.progress(edition.id)
    assert progress is not None
    assert progress.progress["steps"]["write"]["writer"] == "template"


async def test_github_uses_the_matching_board_even_for_an_unfinished_week(app: TestApp) -> None:
    set_clock(app, local(2026, 12, 7, 10))  # 周一，周报实际取材时长也不到一天
    await ingest(app, ("github-trending-weekly",))
    shelf = await app.container.editorial.browse.execute("source:github")
    assert shelf.daily[-1].entries == 0 < shelf.weekly[-1].entries
    with pytest.raises(RequestRefused):
        await request(app, "source:github", DAILY, "2026-12-07")
    await ingest(app, ("github-trending-daily",))
    for kind, key in [(DAILY, "2026-12-07"), (WEEKLY, THIS_WEEK)]:
        first = "让编程助手按需查找工具输出" if kind is DAILY else "在个人电脑上运行模型"
        purposes = {"S1": first, **{f"S{i}": None for i in range(2, 11)}}
        app.model.script(answer({"projects": purposes}))
        edition = await generate(app, "source:github", kind, key)
        assert edition.status == EditionStatus.PUBLISHED
        assert edition.writer is Writer.MODEL
        assert edition.draft is not None
        assert edition.draft.sections[0].paragraphs == (f"{first}[S1]",)
        assert len(edition.draft.sections) == len(edition.materials) == 10
        assert app.renderer.documents[-1].project_guide
        assert "当天的日报" not in app.model.calls[-1][1].content
        assert {a.feed_slug for m in edition.materials for a in m.story.appearances} == {
            f"github-trending-{kind.value}"
        }
        assert all(m.story.daily_peaks for m in edition.materials)
        assert any(m.story.lead.language for m in edition.materials)
        for m, section in zip(edition.materials, edition.draft.sections, strict=True):
            item = m.story.lead
            assert section.title == item.title
            assert section.refs == [m.ref]
            if item.language:
                assert item.language in section.kicker
            if item.heat is not None:
                assert f"新增 Star 峰值 {item.heat:,.0f}" in section.kicker


async def test_a_weekly_edition_builds_on_the_published_dailies(app: TestApp) -> None:
    await ingest(app)
    app.model.script(answer(headline="周五的日报标题"))
    await generate(app)

    app.model.script(answer(headline="这一周的周报"))
    weekly = await generate(app, kind=WEEKLY, period=THIS_WEEK)

    assert weekly.status is EditionStatus.PUBLISHED
    assert (weekly.period.kind, weekly.period.key) == (WEEKLY, THIS_WEEK)
    assert weekly.draft is not None
    assert weekly.draft.headline == "这一周的周报"
    assert weekly.stats is not None
    assert weekly.stats.bucket_seconds == 86400
    assert len(weekly.materials) == min(material_limit(Scope.all(), WEEKLY), weekly.stats.stories)
    material = app.model.calls[-1][1].content
    assert "这是周报" in material
    assert "# 逐日脉络" in material
    assert "当天的日报：《周五的日报标题》" in material


async def test_concurrent_claims_never_take_the_same_edition(app: TestApp) -> None:
    await ingest(app)
    for scope in ("all", "category:general", "category:tech"):
        await request(app, scope)

    claimed = await asyncio.gather(*(app.container.editorial.claim.execute() for _ in range(4)))

    ids = [edition.id for edition in claimed if edition is not None]
    assert len(ids) == len(set(ids)) == 3
    assert claimed.count(None) == 1


# ---------------------------------------------------------------- 请求：不重复、修订号、拒绝


async def test_concurrent_requests_for_the_same_period_register_one_edition(app: TestApp) -> None:
    await ingest(app)

    # 读者连点几下，或者几个页面同时点了「生成」：咨询锁让它们排队，后到的拿到先到的那一版
    editions = await asyncio.gather(*(request(app) for _ in range(6)))

    assert len({edition.id for edition in editions}) == 1
    assert await app.scalar("SELECT count(*) FROM editions") == 1
    assert {edition.revision for edition in editions} == {1}


async def test_requests_are_idempotent_while_queued_and_create_revisions_later(
    app: TestApp,
) -> None:
    await ingest(app)
    first = await request(app)
    assert (await request(app)).id == first.id  # 重复点击不会重复花钱
    assert await app.scalar("SELECT count(*) FROM editions") == 1

    app.model.script(answer(headline="第一版"))
    claimed = await claim(app)
    assert (await request(app)).id == first.id  # 生成中也一样
    await app.container.editorial.run.execute(claimed)

    second = await request(app)  # 发表之后再请求：新的一版，旧版保留
    assert (second.revision, second.status) == (2, EditionStatus.QUEUED)
    assert second.id != first.id

    editions = app.container.editorial.editions
    newest = await editions.find("all", DAILY, TODAY)
    assert newest is not None
    assert newest.id == second.id  # 不给修订号时取最新的一版，排队中的也算
    first_again = await editions.find("all", DAILY, TODAY, revision=1)
    assert first_again is not None
    assert first_again.draft is not None
    assert first_again.draft.headline == "第一版"
    briefs = await editions.revisions("all", DAILY, TODAY)
    assert [(b.revision, b.status, b.headline) for b in briefs] == [
        (2, "queued", None),
        (1, "published", "第一版"),
    ]
    assert [b.id for b in await editions.recent(10)] == [first.id]  # 只列发表了的

    # 第二版没能生成出来：「最新的一版」跳过失败的
    await app.execute("UPDATE editions SET status = 'failed' WHERE revision = 2")
    fallback = await editions.find("all", DAILY, TODAY)
    assert fallback is not None
    assert fallback.revision == 1
    assert (await editions.latest("all", DAILY, [TODAY, "2026-12-10"]))[TODAY].revision == 1


@pytest.mark.parametrize(
    ("scope", "kind", "period", "reason"),
    [
        ("category:sports", DAILY, TODAY, "invalid"),
        ("weibo", DAILY, TODAY, "invalid"),
        ("source:nope", DAILY, TODAY, "invalid"),
        ("all", DAILY, "2026-13-01", "invalid"),
        ("all", DAILY, "2026-12-1", "invalid"),
        ("all", WEEKLY, "2026-W60", "invalid"),
        ("all", WEEKLY, TODAY, "invalid"),
        ("all", DAILY, "2026-12-12", "invalid"),  # 还没开始
        ("all", WEEKLY, "2026-W51", "invalid"),
        ("all", DAILY, "2026-12-01", "no_data"),  # 那段时间什么都没采集
        ("category:finance", DAILY, "2026-12-10", "no_data"),
        ("source:zhihu", DAILY, TODAY, "no_data"),  # 这个平台没抓过
    ],
)
async def test_requests_are_refused_with_a_reason(
    app: TestApp, scope: str, kind: EditionKind, period: str, reason: str
) -> None:
    await ingest(app)

    with pytest.raises(RequestRefused) as refused:
        await request(app, scope, kind, period)

    assert refused.value.reason == reason
    assert await app.scalar("SELECT count(*) FROM editions") == 0


async def test_concurrent_scopes_share_the_same_daily_budget(app: TestApp) -> None:
    await ingest(app)
    limited = RequestEdition(
        uow_factory=lambda: SqlEditorialUnitOfWork(app.engine),
        stories=app.container.editorial.stories,
        clock=app.clock,
        tz=TZ,
        daily_limit=1,
    )

    async def submit(scope: str) -> str:
        try:
            await limited.execute(scope_key=scope, kind=DAILY, period_key=TODAY)
        except RequestRefused as exc:
            return exc.reason
        return "accepted"

    outcomes = await asyncio.gather(
        *(
            submit(scope)
            for scope in (
                "all",
                "category:general",
                "category:tech",
                "source:weibo",
            )
        )
    )
    assert sorted(outcomes) == ["accepted", "limit", "limit", "limit"]
    assert await app.scalar("SELECT count(*) FROM editions") == 1


async def test_the_daily_limit_caps_requests(app: TestApp) -> None:
    await ingest(app)
    limited = RequestEdition(
        uow_factory=lambda: SqlEditorialUnitOfWork(app.engine),
        stories=app.container.editorial.stories,
        clock=app.clock,
        tz=TZ,
        daily_limit=1,
    )
    first = await limited.execute(scope_key="all", kind=DAILY, period_key=TODAY)
    # 同一期还在排队：直接返回那一版，不占名额
    again = await limited.execute(scope_key="all", kind=DAILY, period_key=TODAY)
    assert again.id == first.id

    with pytest.raises(RequestRefused) as refused:
        await limited.execute(scope_key="category:tech", kind=DAILY, period_key=TODAY)
    assert refused.value.reason == "limit"

    # 过了 24 小时，名额恢复
    app.clock.advance(timedelta(days=1, seconds=1))
    later = await limited.execute(scope_key="source:weibo", kind=DAILY, period_key=TODAY)
    assert later.scope.key == "source:weibo"


# ---------------------------------------------------------------- 任务：租期、栅栏、失败


async def test_an_expired_lease_lets_another_runner_take_over_and_fences_the_stale_one(
    app: TestApp,
) -> None:
    await ingest(app)
    requested = await request(app)
    stale = await claim(app)
    assert stale.attempts == 1
    assert await app.container.editorial.claim.execute() is None  # 租期之内别人领不走

    app.clock.advance(LEASE + timedelta(seconds=1))  # 第一个执行器多半已经崩溃
    fresh = await claim(app)
    assert (fresh.id, fresh.attempts) == (requested.id, 2)

    # 迟到的那一次终于动了：第一次写进度就发现这一版已经不归它，随即停手，连模型都不调
    await app.container.editorial.run.execute(stale)
    row = await stored(app, requested.id)
    assert (row.status, row.attempts, row.draft) == (EditionStatus.RUNNING, 2, None)
    assert app.model.calls == []

    app.model.script(answer(headline="接手的那一版"))
    await app.container.editorial.run.execute(fresh)
    row = await stored(app, requested.id)
    assert row.status is EditionStatus.PUBLISHED
    assert row.draft is not None
    assert row.draft.headline == "接手的那一版"
    published = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE event_type = 'editorial.edition_published'"
    )
    assert published == 1


async def test_a_runner_overtaken_while_the_model_writes_stops_without_publishing(
    app: TestApp,
) -> None:
    await ingest(app)
    requested = await request(app)
    slow = await claim(app)

    async def takeover() -> None:
        # 模型写得太慢，租期过了，另一个执行器把这一版领走
        app.clock.advance(LEASE + timedelta(seconds=1))
        await claim(app)

    app.model.meanwhile = takeover
    app.model.script(answer(headline="写得太慢的那一版"))
    await app.container.editorial.run.execute(slow)

    # 校对之后那次写进度发现已被接手：这一次的稿子不要了，那一行原样留给接手的执行器
    row = await stored(app, requested.id)
    assert (row.status, row.attempts, row.draft) == (EditionStatus.RUNNING, 2, None)
    assert len(app.model.calls) == 1
    published = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE event_type = 'editorial.edition_published'"
    )
    assert published == 0


async def test_publishing_is_fenced_even_when_progress_writes_never_noticed(
    app: TestApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """进度板是第一道栅栏，发表时还有第二道：进度一次都没写成（比如数据库一时不可用）
    的执行器不会发现自己已被取代，但发表那一步会重新核对领取次数。"""

    class BlindBoard:
        async def post(self, *args: object, **kwargs: object) -> bool:
            return True

    await ingest(app)
    requested = await request(app)
    stale = await claim(app)
    app.clock.advance(LEASE + timedelta(seconds=1))
    await claim(app)

    monkeypatch.setattr(app.container.editorial.run, "_progress", BlindBoard())
    app.model.script(answer(headline="迟到的那一版"))
    await app.container.editorial.run.execute(stale)

    assert len(app.model.calls) == 1  # 这一次它确实写完了，也排了版
    assert len(app.renderer.documents) == 1
    row = await stored(app, requested.id)
    assert (row.status, row.attempts, row.draft) == (EditionStatus.RUNNING, 2, None)
    assert await app.scalar("SELECT count(*) FROM edition_reports") == 0  # 但什么都没留下
    published = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE event_type = 'editorial.edition_published'"
    )
    assert published == 0


async def test_a_stale_runner_neither_writes_progress_nor_extends_the_lease(
    app: TestApp,
) -> None:
    await ingest(app)
    requested = await request(app)
    stale = await claim(app)
    app.clock.advance(LEASE + timedelta(seconds=1))
    taken_over_at = app.clock.now()
    await claim(app)  # 第二个执行器接手，租期到 taken_over_at + LEASE
    app.clock.advance(timedelta(minutes=2))

    await app.container.editorial.run.execute(stale)

    assert app.model.calls == []
    progress = await app.container.editorial.editions.progress(requested.id)
    assert progress is not None
    assert progress.seq == 0
    assert (await stored(app, requested.id)).lease_until == taken_over_at + LEASE


async def test_an_edition_abandoned_too_often_is_failed(app: TestApp) -> None:
    await ingest(app)
    requested = await request(app)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        claimed = await claim(app)
        assert claimed.attempts == attempt
        app.clock.advance(LEASE + timedelta(seconds=1))  # 每次领取之后执行器都崩溃了

    assert await app.container.editorial.claim.execute() is None

    edition = await stored(app, requested.id)
    assert (edition.status, edition.attempts) == (EditionStatus.FAILED, MAX_ATTEMPTS)
    assert edition.error is not None
    assert f"{MAX_ATTEMPTS} 次" in edition.error


async def test_an_unexpected_error_requeues_the_edition_until_attempts_run_out(
    app: TestApp,
) -> None:
    await ingest(app)
    requested = await request(app)
    edition = requested

    for attempt in range(1, MAX_ATTEMPTS + 1):
        app.model.script(RuntimeError("撰稿时的意外"))
        claimed = await claim(app)
        assert claimed.attempts == attempt
        await app.container.editorial.run.execute(claimed)  # 意外不会冒出用例之外
        edition = await stored(app, requested.id)
        assert edition.error is not None
        assert "RuntimeError: 撰稿时的意外" in edition.error
        if attempt < MAX_ATTEMPTS:
            assert (edition.status, edition.lease_until) == (EditionStatus.QUEUED, None)

    assert edition.status is EditionStatus.FAILED
    assert await app.container.editorial.claim.execute() is None
    published = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE event_type = 'editorial.edition_published'"
    )
    assert published == 0


async def test_a_period_without_material_at_run_time_fails_without_retry(app: TestApp) -> None:
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # 11 日：甲乙丙在榜
    app.clock.advance(H)
    app.gateway.set_v2ex_board("丁", "戊", "己")
    await app.fetch("v2ex-hot")  # 11 日：换成丁戊己，此后 12 日一整天没有采集
    app.clock.advance(timedelta(days=2))
    app.gateway.set_v2ex_board("甲", "乙", "丙")
    await app.fetch("v2ex-hot")  # 13 日：甲乙丙回到榜上

    # 报架按「最早、最晚在榜」估算，甲乙丙横跨 12 日，所以请求被接受；
    # 取材时翻快照，12 日没有任何一个条目被观察到在榜，写不出东西
    requested = await request(app, scope="source:v2ex", period="2026-12-12")
    claimed = await claim(app)
    await app.container.editorial.run.execute(claimed)

    edition = await stored(app, requested.id)
    assert (edition.status, edition.attempts) == (EditionStatus.FAILED, 1)
    assert edition.error is not None
    assert "没有采集到任何内容" in edition.error
    assert app.model.calls == []
    assert await app.container.editorial.claim.execute() is None


async def test_a_flash_counts_only_for_the_day_it_first_appeared(app: TestApp) -> None:
    await app.fetch("sina-finance-live")  # 11 日采集到一批快讯
    app.clock.advance(10 * H)  # 当地 12 日 02:00
    again = await app.fetch("sina-finance-live")  # 还是那一批：只续上「最后见到」的时间
    assert again.outcome is FetchOutcome.UNCHANGED

    # 报架与取材口径一致：快讯只算进第一次见到它的那一天，12 日没有数据，请求当场被拒
    with pytest.raises(RequestRefused) as refused:
        await request(app, scope="source:sina-finance", period="2026-12-12")
    assert refused.value.reason == "no_data"


# ---------------------------------------------------------------- 定稿


async def test_an_edition_requested_after_the_period_closed_is_final(app: TestApp) -> None:
    await ingest(app)
    app.model.script(answer())
    draft = await generate(app)  # 当天下午生成的：这一天还没过完
    assert (draft.final, draft.cutoff) == (False, ASKED)

    set_clock(app, local(2026, 12, 12, 8, 0))  # 第二天早上再要一次
    app.model.script(answer())
    final = await generate(app)

    assert (final.revision, final.final, final.cutoff) == (2, True, day(TODAY).end)
    assert [document.final for document in app.renderer.documents] == [False, True]


# ---------------------------------------------------------------- 排版与报告


async def test_the_published_edition_carries_a_typeset_report(app: TestApp) -> None:
    await ingest(app, MANY)
    app.model.script(answer(headline="排成报告的那一版"))

    edition = await generate(app)

    # 交给排版器的文档：标题、署名、素材都来自这一版，发表时间就是库里记的那个
    [document] = app.renderer.documents
    assert (document.title, document.scope, document.kind_label) == ("全网日报", "全网", "日报")
    assert (document.period_key, document.issue, document.revision) == (TODAY, "12-11", 1)
    assert (document.headline, document.by_model, document.writer) == (
        "排成报告的那一版",
        True,
        "scripted-model",
    )
    assert (document.final, document.published) == (False, "2026年12月11日 16:01")
    assert len(document.materials) == len(edition.materials)
    assert {m.ref for m in document.materials if m.cited} == {"S1", "S2", "S3"}

    # 概况记在这一版上；PDF 和预览图另存，和发表在同一个事务里
    assert edition.report is not None
    report = await app.container.editorial.editions.report(edition.id)
    assert report is not None
    assert report.pdf == f"%PDF-stub 全网日报 {TODAY} v1".encode()
    assert (report.scope_label, report.kind, report.period_key, report.revision) == (
        "全网",
        DAILY,
        TODAY,
        1,
    )
    assert (edition.report.pages, edition.report.size, edition.report.layout) == (
        len(document.sections) + 1,
        len(report.pdf),
        "stub",
    )
    assert await app.container.editorial.editions.cover(edition.id) == b"\x89PNG stub"
    assert await app.scalar("SELECT count(*) FROM edition_reports") == 1

    # 进度里多了「排版」这一步的读数
    progress = await app.container.editorial.editions.progress(edition.id)
    assert progress is not None
    assert progress.progress["steps"]["typeset"] == {
        "pages": edition.report.pages,
        "bytes": len(report.pdf),
    }

    # 列表里也带着概况，页面据此显示「几页」
    [brief] = await app.container.editorial.editions.recent(5)
    assert brief.report == edition.report


async def test_the_template_edition_is_typeset_too_and_says_why_no_model(app: TestApp) -> None:
    await ingest(app)
    app.model.script(ModelNotConfigured("没有配置模型"))

    edition = await generate(app)

    [document] = app.renderer.documents
    assert (document.by_model, document.writer, document.reason) == (
        False,
        "规则模板",
        "还没有配置模型",
    )
    assert document.notes == ()  # 降级原因单独放在正文前面，不混进校对提醒
    assert edition.report is not None


async def test_a_typesetting_failure_fails_the_edition_without_calling_the_model_again(
    app: TestApp,
) -> None:
    await ingest(app)
    app.model.script(answer())
    app.renderer.error = TypesettingError("排版失败：版面里有一处写错了")

    edition = await generate(app)

    # 排版是确定的，再跑一遍结果一样：不放回队列，更不会再花一次模型的钱
    assert (edition.status, edition.attempts) == (EditionStatus.FAILED, 1)
    assert edition.error == "排版失败：版面里有一处写错了"
    assert (edition.draft, edition.report) == (None, None)
    assert len(app.model.calls) == 1
    assert await app.container.editorial.claim.execute() is None
    assert await app.container.editorial.editions.report(edition.id) is None
    assert await app.scalar("SELECT count(*) FROM edition_reports") == 0
    published = await app.scalar(
        "SELECT count(*) FROM outbox_events WHERE event_type = 'editorial.edition_published'"
    )
    assert published == 0


async def test_an_unexpected_typesetting_error_is_retried_like_any_other(app: TestApp) -> None:
    await ingest(app)
    app.model.script(answer())
    app.renderer.error = RuntimeError("内存不够")

    edition = await generate(app)

    assert (edition.status, edition.attempts) == (EditionStatus.QUEUED, 1)
    assert edition.error == "RuntimeError: 内存不够"


# ---------------------------------------------------------------- 报架


async def test_shelf_shows_which_days_have_data_and_editions(app: TestApp) -> None:
    await ingest(app)
    browse = app.container.editorial.browse

    shelf = await browse.execute("all")

    assert shelf.scope.label == "全网"
    assert shelf.daily[0].period.key == "2026-11-28"
    assert shelf.daily[-1].period.key == TODAY  # 由远到近，最后一格是今天
    assert len(shelf.daily) == 14
    assert [slot.period.key for slot in shelf.weekly] == [f"2026-W{n}" for n in range(45, 51)]
    assert [slot.entries > 0 for slot in shelf.daily] == [False] * 13 + [True]
    assert [slot.closed for slot in shelf.daily] == [True] * 13 + [False]
    assert all(slot.edition is None for slot in shelf.daily)

    app.model.script(answer(headline="报架上的一期"))
    await generate(app)
    shelf = await browse.execute("all")
    latest = shelf.daily[-1].edition
    assert latest is not None
    assert (latest.status, latest.headline, latest.revision) == ("published", "报架上的一期", 1)
    assert shelf.weekly[-1].edition is None

    quiet = await browse.execute("source:zhihu")
    assert all(slot.entries == 0 for slot in quiet.daily)
    with pytest.raises(RequestRefused):
        await browse.execute("source:nope")


# ---------------------------------------------------------------- HTTP 接口


async def test_http_api_for_editions(app: TestApp) -> None:
    await ingest(app)
    transport = httpx.ASGITransport(app=create_app(app.container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        info = (await client.get("/api/v1/editorial")).json()
        assert info["model"] == "scripted-model"
        assert info["timezone"] == "Asia/Shanghai"
        assert "auto" not in info  # 解读只在读者要的时候才生成，没有「自动出刊」
        assert (info["today"]["key"], info["this_week"]["key"]) == (TODAY, THIS_WEEK)
        scopes = {scope["key"]: scope for scope in info["scopes"]}
        assert {"all", "category:tech", "category:finance", "source:weibo"} <= set(scopes)
        assert (scopes["all"]["label"], scopes["all"]["sources"]) == ("全网", 15)
        assert scopes["source:weibo"]["category"] == "general"

        shelf = (await client.get("/api/v1/editions/shelf", params={"scope": "all"})).json()
        assert len(shelf["daily"]) == 14
        assert shelf["daily"][-1]["period"]["key"] == TODAY
        assert shelf["daily"][-1]["entries"] > 0
        assert shelf["daily"][-1]["edition"] is None
        bad_shelf = await client.get("/api/v1/editions/shelf", params={"scope": "category:sports"})
        assert bad_shelf.status_code == 422

        assert (await client.get(f"/api/v1/editions/daily/{TODAY}")).status_code == 404

        async def post(scope: str, kind: str, period: str) -> httpx.Response:
            return await client.post(
                "/api/v1/editions", json={"scope": scope, "kind": kind, "period": period}
            )

        assert (await post("category:sports", "daily", TODAY)).status_code == 422
        assert (await post("all", "daily", "2026-12-01")).status_code == 409
        assert (await post("all", "monthly", TODAY)).status_code == 422

        created = await post("all", "daily", TODAY)
        assert created.status_code == 202
        queued = created.json()
        assert (queued["status"], queued["revision"], queued["content"]) == ("queued", 1, None)
        assert queued["report"] is None  # 发表了才有报告
        assert queued["period"]["label"] == "2026年12月11日 星期五"
        assert (queued["progress"]["status"], queued["progress"]["seq"]) == ("queued", 0)
        edition_id = queued["id"]
        assert (await post("all", "daily", TODAY)).json()["id"] == edition_id  # 重复点击

        # 传入容器时接口进程不启动执行器：这里自己领取并生成
        app.model.script(answer(headline="接口里的解读"))
        await app.container.editorial.run.execute(await claim(app))

        found = await client.get(f"/api/v1/editions/daily/{TODAY}", params={"scope": "all"})
        assert found.status_code == 200
        edition = found.json()
        assert edition["id"] == edition_id
        assert (edition["status"], edition["writer"], edition["model"]) == (
            "published",
            "model",
            "scripted-model",
        )
        assert (edition["final"], edition["cutoff"], edition["progress"]) == (
            False,
            "2026-12-11T08:01:00Z",
            None,
        )
        content = edition["content"]
        assert content["headline"] == "接口里的解读"
        assert content["refs"] == ["S1", "S2", "S3"]
        assert [section["refs"] for section in content["sections"]] == [["S1", "S2"], ["S3"]]
        materials = edition["materials"]
        assert materials[0]["ref"] == "S1"
        assert all(m["appearances"] and m["appearances"][0]["url"] for m in materials)
        assert edition["stats"]["selected"] == len(materials)
        assert edition["usage"]["calls"] == 1
        assert [(r["revision"], r["status"]) for r in edition["revisions"]] == [(1, "published")]

        # 成品是一份 PDF：地址在这一版上，直接拿去当链接
        report = edition["report"]
        base = f"/api/v1/editions/{edition_id}"
        assert (report["url"], report["download_url"], report["cover_url"]) == (
            f"{base}/report.pdf",
            f"{base}/report.pdf?download=1",
            f"{base}/cover.png",
        )
        assert edition["revisions"][0]["report"] == report
        pdf = await client.get(report["url"])
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.content == f"%PDF-stub 全网日报 {TODAY} v1".encode()
        assert (report["pages"], report["size"]) == (3, len(pdf.content))
        assert "immutable" in pdf.headers["cache-control"]  # 发表之后不再改
        opened = pdf.headers["content-disposition"]
        assert opened.startswith("inline; ")
        assert f'filename="BuzzHive-daily-{TODAY}-v1.pdf"' in opened
        # 中文文件名按 RFC 5987 编码：BuzzHive-全网日报-2026-12-11-v1.pdf
        assert (
            f"filename*=UTF-8''BuzzHive-%E5%85%A8%E7%BD%91%E6%97%A5%E6%8A%A5-{TODAY}-v1.pdf"
            in opened
        )
        saved = await client.get(report["download_url"])
        assert saved.headers["content-disposition"].startswith("attachment; ")
        assert saved.content == pdf.content
        cover = await client.get(report["cover_url"])
        assert (cover.status_code, cover.headers["content-type"]) == (200, "image/png")
        assert cover.content == b"\x89PNG stub"
        assert (await client.get(f"/api/v1/editions/{uuid4()}/report.pdf")).status_code == 404
        assert (await client.get(f"/api/v1/editions/{uuid4()}/cover.png")).status_code == 404

        first = await client.get(f"/api/v1/editions/daily/{TODAY}", params={"revision": 1})
        assert first.json()["id"] == edition_id
        missing = await client.get(f"/api/v1/editions/daily/{TODAY}", params={"revision": 2})
        assert missing.status_code == 404
        zero = await client.get(f"/api/v1/editions/daily/{TODAY}", params={"revision": 0})
        assert zero.status_code == 422
        assert (await client.get(f"/api/v1/editions/weekly/{THIS_WEEK}")).status_code == 404
        assert (await client.get("/api/v1/editions/daily/2026-13-01")).status_code == 422

        by_id = await client.get(f"/api/v1/editions/{edition_id}")
        assert by_id.json()["content"]["headline"] == "接口里的解读"
        assert (await client.get(f"/api/v1/editions/{uuid4()}")).status_code == 404

        listed = (await client.get("/api/v1/editions")).json()
        assert [(b["id"], b["headline"], b["writer"]) for b in listed] == [
            (edition_id, "接口里的解读", "model")
        ]

        events = await client.get(f"/api/v1/editions/{edition_id}/events")
        assert events.status_code == 200
        assert events.headers["content-type"].startswith("text/event-stream")
        parsed = parse_sse(events.text)
        assert [name for name, _ in parsed] == ["progress", "done"]
        assert parsed[0][1]["status"] == "published"
        assert parsed[0][1]["steps"]["select"]["selected"] == len(materials)
        assert parsed[0][1]["steps"]["typeset"]["pages"] == report["pages"]
        assert parsed[1][1] == {"status": "published"}
        assert (await client.get(f"/api/v1/editions/{uuid4()}/events")).status_code == 404

        shelf = (await client.get("/api/v1/editions/shelf")).json()
        assert shelf["daily"][-1]["edition"]["headline"] == "接口里的解读"
        assert shelf["daily"][-1]["edition"]["report"] == report

        # 超过生成次数的上限：429
        app.container.editorial.request = RequestEdition(
            uow_factory=lambda: SqlEditorialUnitOfWork(app.engine),
            stories=app.container.editorial.stories,
            clock=app.clock,
            tz=TZ,
            daily_limit=1,
        )
        assert (await post("category:tech", "daily", TODAY)).status_code == 429


async def test_sse_streams_progress_until_the_edition_is_published(app: TestApp) -> None:
    await ingest(app)
    requested = await request(app)
    app.model.script(answer())

    async def run_in_background() -> None:
        await asyncio.sleep(0.2)  # 让页面先连上，看到「排队中」
        await app.container.editorial.run.execute(await claim(app))

    transport = httpx.ASGITransport(app=create_app(app.container))
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        asyncio.timeout(10),
    ):
        response, _ = await asyncio.gather(
            client.get(f"/api/v1/editions/{requested.id}/events"), run_in_background()
        )

    events = parse_sse(response.text)
    assert events[-1] == ("done", {"status": "published"})
    progress = [data for name, data in events if name == "progress"]
    assert progress[0]["status"] == "queued"
    assert progress[-1]["status"] == "published"
    seqs = [snapshot["seq"] for snapshot in progress]
    assert seqs == sorted(seqs)  # 有变化才推，序号不会倒退
    assert Counter(name for name, _ in events)["done"] == 1


# ---------------------------------------------------------------- 命令行


async def test_cli_brief_generates_an_edition_and_saves_the_pdf(
    app: TestApp, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    await ingest(app)
    app.model.script(answer(headline="命令行里的解读"))

    code = await cmd_brief(
        app.container,
        argparse.Namespace(
            kind="daily", period=None, scope="all", out=str(tmp_path), text=True, plain=False
        ),
    )

    out = capsys.readouterr().out
    assert code == 0
    saved = tmp_path / f"BuzzHive-全网日报-{TODAY}-v1.pdf"  # 给的是目录：文件名自动起
    assert saved.read_bytes() == f"%PDF-stub 全网日报 {TODAY} v1".encode()
    assert str(saved) in out
    # --text：顺带把正文打印出来
    assert "命令行里的解读" in out
    assert "[S1]" in out
    assert "素材" in out

    # 不加 --text 只报告文件存在哪里
    app.model.script(answer(headline="第二版"))
    target = tmp_path / "second.pdf"
    again = await cmd_brief(
        app.container,
        argparse.Namespace(
            kind="daily", period=None, scope="all", out=str(target), text=False, plain=False
        ),
    )
    quiet = capsys.readouterr().out
    assert again == 0
    assert target.read_bytes() == f"%PDF-stub 全网日报 {TODAY} v2".encode()
    assert "第二版" not in quiet

    refused = await cmd_brief(
        app.container,
        argparse.Namespace(
            kind="daily", period="2026-12-01", scope="all", out=None, text=False, plain=True
        ),
    )
    assert refused == 1
    assert "不能生成" in capsys.readouterr().err
