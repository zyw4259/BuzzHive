"""FetchFeed 用例的单元测试。

用内存里的假实现替换全部端口（仓储、注册表、HTTP、时钟），不需要数据库和网络。
这正是端口与适配器结构带来的好处：用例的每条分支都能在毫秒内验证。
"""

import copy
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Any, Self
from uuid import UUID

from buzzhive.ingestion.application.fetch_feed import FetchFeed
from buzzhive.ingestion.application.ports import (
    CatalogSyncResult,
    ClaimedFeed,
    HttpClient,
    HttpResponse,
)
from buzzhive.ingestion.domain.breaker import BreakerState
from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.errors import SourceUnavailable
from buzzhive.ingestion.domain.feed import Feed, FetchOutcome, FetchRun, SourceDef
from buzzhive.ingestion.events import FeedDegraded, FeedFetched
from buzzhive.shared.clock import FixedClock
from buzzhive.shared.events import DomainEvent
from buzzhive.shared.ids import new_id
from buzzhive.shared.types import FeedKind, ItemType

T0 = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)

# ---------------------------------------------------------------- 假实现


class Database:
    """假的数据库：只有提交过的内容才留在这里。"""

    def __init__(self, feed: Feed) -> None:
        self.feeds: dict[UUID, Feed] = {feed.id: feed}
        self.runs: list[FetchRun] = []
        self.events: list[DomainEvent] = []


class FakeFeedRepository:
    def __init__(self, staged: dict[UUID, Feed]) -> None:
        self._staged = staged

    async def get(self, feed_id: UUID, *, for_update: bool = False) -> Feed | None:
        return self._staged.get(feed_id)

    async def get_by_slug(self, slug: str) -> Feed | None:
        return next((f for f in self._staged.values() if f.slug == slug), None)

    async def claim_due(self, now: datetime, *, limit: int, lease: timedelta) -> list[ClaimedFeed]:
        return []

    async def save(self, feed: Feed) -> None:
        self._staged[feed.id] = feed

    async def sync_catalog(
        self, source_defs: Sequence[SourceDef], now: datetime
    ) -> CatalogSyncResult:
        return CatalogSyncResult(0, 0, 0, 0)


class FakeRunRepository:
    def __init__(self, staged: list[FetchRun]) -> None:
        self._staged = staged

    async def add(self, run: FetchRun) -> None:
        self._staged.append(run)


class FakeUnitOfWork:
    """只有 commit() 之后，改动才写回 Database；否则全部丢弃。"""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def __aenter__(self) -> Self:
        self._feeds = copy.deepcopy(self._db.feeds)
        self._runs = list(self._db.runs)
        self._events: list[DomainEvent] = []
        self.feeds = FakeFeedRepository(self._feeds)
        self.runs = FakeRunRepository(self._runs)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def add_event(self, event: DomainEvent) -> None:
        self._events.append(event)

    async def commit(self) -> None:
        self._db.feeds = self._feeds
        self._db.runs = self._runs
        self._db.events.extend(self._events)


class ScriptedAdapter:
    """按脚本依次返回条目或抛出异常。"""

    def __init__(self, *script: list[RawEntry] | Exception) -> None:
        self._script = list(script)

    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        step = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(step, Exception):
            raise step
        return step


class SingleAdapterRegistry:
    def __init__(self, adapter: ScriptedAdapter) -> None:
        self._adapter = adapter

    def get(self, name: str) -> ScriptedAdapter:
        return self._adapter


class NullHttp:
    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        raise AssertionError("这些测试里的适配器不应发出请求")


class NullGateway:
    @asynccontextmanager
    async def session(self, feed_slug: str) -> AsyncGenerator[HttpClient]:
        yield NullHttp()


def entries(*ids: str) -> list[RawEntry]:
    return [RawEntry(external_id=i, title=f"标题 {i}", url=f"https://x.test/{i}") for i in ids]


def setup(
    *script: list[RawEntry] | Exception, min_entries: int = 2
) -> tuple[FetchFeed, Database, FixedClock, UUID]:
    feed = Feed(
        id=new_id(),
        source_id=new_id(),
        source_slug="demo",
        slug="demo-hot",
        name="演示榜单",
        kind=FeedKind.RANKING,
        item_type=ItemType.HOT_TOPIC,
        adapter="scripted",
        config={},
        base_interval=timedelta(minutes=10),
        current_interval=timedelta(minutes=10),
        min_entries=min_entries,
        enabled=True,
        next_run_at=T0,
    )
    db = Database(feed)
    clock = FixedClock(T0)
    use_case = FetchFeed(
        uow_factory=lambda: FakeUnitOfWork(db),
        registry=SingleAdapterRegistry(ScriptedAdapter(*script)),
        gateway=NullGateway(),
        clock=clock,
    )
    return use_case, db, clock, feed.id


# ---------------------------------------------------------------- 测试


async def test_success_records_run_reschedules_and_publishes_event() -> None:
    use_case, db, _, feed_id = setup(entries("a", "b", "c"))

    report = await use_case.execute(feed_id)

    assert report.outcome is FetchOutcome.CHANGED
    assert report.entry_count == 3
    feed = db.feeds[feed_id]
    assert feed.next_run_at == T0 + timedelta(minutes=10)
    assert feed.last_success_at == T0
    assert [run.outcome for run in db.runs] == [FetchOutcome.CHANGED]

    [event] = db.events
    assert isinstance(event, FeedFetched)
    assert event.changed is True
    assert event.run_id == db.runs[0].id
    assert [(e.external_id, e.rank) for e in event.entries] == [("a", 1), ("b", 2), ("c", 3)]


async def test_identical_content_is_reported_unchanged_and_slows_the_feed() -> None:
    use_case, db, _, feed_id = setup(entries("a", "b"))

    await use_case.execute(feed_id)
    report = await use_case.execute(feed_id)

    assert report.outcome is FetchOutcome.UNCHANGED
    assert db.feeds[feed_id].current_interval == timedelta(minutes=15)
    second = db.events[1]
    assert isinstance(second, FeedFetched)
    assert second.changed is False  # 仍然发布事件，让在榜时间得以延续


async def test_unavailable_source_is_recorded_as_failure_without_event() -> None:
    use_case, db, _, feed_id = setup(SourceUnavailable("HTTP 503"))

    report = await use_case.execute(feed_id)

    assert report.outcome is FetchOutcome.FAILED
    assert report.error == "SourceUnavailable: HTTP 503"
    assert db.events == []
    assert db.feeds[feed_id].breaker.consecutive_failures == 1
    assert db.runs[0].error == "SourceUnavailable: HTTP 503"


async def test_too_few_entries_is_parse_drift() -> None:
    use_case, db, _, feed_id = setup(entries("only-one"), min_entries=5)

    report = await use_case.execute(feed_id)

    assert report.outcome is FetchOutcome.DRIFT
    assert "少于预期的 5 条" in (report.error or "")
    assert db.events == []


async def test_adapter_bug_is_contained_as_drift() -> None:
    """适配器里未预料的异常不会向外传播，工作进程不会因此崩溃。"""
    use_case, db, _, feed_id = setup(KeyError("data"))

    report = await use_case.execute(feed_id)

    assert report.outcome is FetchOutcome.DRIFT
    assert "适配器异常 KeyError" in (report.error or "")
    assert len(db.runs) == 1


async def test_breaker_opens_after_five_failures_and_alerts_once() -> None:
    use_case, db, clock, feed_id = setup(SourceUnavailable("down"))

    for _ in range(7):
        await use_case.execute(feed_id)
        clock.advance(timedelta(hours=1))

    feed = db.feeds[feed_id]
    assert feed.breaker.state is BreakerState.OPEN
    degraded = [e for e in db.events if isinstance(e, FeedDegraded)]
    assert len(degraded) == 1  # 只在由闭合转为打开时告警一次
    assert degraded[0].consecutive_failures == 5


async def test_recovery_closes_breaker() -> None:
    use_case, db, _, feed_id = setup(
        *[SourceUnavailable("down")] * 5,
        entries("a", "b"),
    )
    for _ in range(5):
        await use_case.execute(feed_id)
    assert db.feeds[feed_id].breaker.state is BreakerState.OPEN

    report = await use_case.execute(feed_id)

    assert report.outcome is FetchOutcome.CHANGED
    assert db.feeds[feed_id].breaker.state is BreakerState.CLOSED
