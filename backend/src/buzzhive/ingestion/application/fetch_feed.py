"""用例：抓取一个 Feed。

这是「一次抓取的固定流程」（模板方法）：适配器只填中间取数那一步，
前后的校验、指纹、状态更新、事件登记都在这里，所有数据源共用。
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from buzzhive.ingestion.application.ports import (
    AdapterRegistry,
    HttpGateway,
    IngestionUowFactory,
)
from buzzhive.ingestion.domain.entry import RawEntry, content_hash, prepare_entries
from buzzhive.ingestion.domain.errors import ParseDrift, SourceError, SourceUnavailable
from buzzhive.ingestion.domain.feed import Feed, FetchOutcome, FetchRun
from buzzhive.ingestion.events import FeedDegraded, FeedFetched, FetchedEntry
from buzzhive.shared.clock import Clock
from buzzhive.shared.ids import new_id

log = logging.getLogger(__name__)

DEFAULT_FETCH_TIMEOUT = timedelta(seconds=90)


@dataclass(frozen=True, slots=True)
class FetchReport:
    feed_slug: str
    outcome: FetchOutcome
    entry_count: int
    duration_ms: int
    next_run_at: datetime
    error: str | None = None


class FetchFeed:
    def __init__(
        self,
        *,
        uow_factory: IngestionUowFactory,
        registry: AdapterRegistry,
        gateway: HttpGateway,
        clock: Clock,
        timeout: timedelta = DEFAULT_FETCH_TIMEOUT,
    ) -> None:
        self._uow_factory = uow_factory
        self._registry = registry
        self._gateway = gateway
        self._clock = clock
        self._timeout = timeout

    async def execute(self, feed_id: UUID) -> FetchReport:
        async with self._uow_factory() as uow:
            snapshot = await uow.feeds.get(feed_id)
        if snapshot is None:
            raise LookupError(f"Feed 不存在：{feed_id}")
        return await self._fetch(snapshot)

    async def by_slug(self, slug: str) -> FetchReport | None:
        """手动抓取。复用找到的 Feed，避免入口自行开事务后再按 ID 重查。"""
        async with self._uow_factory() as uow:
            snapshot = await uow.feeds.get_by_slug(slug)
        return None if snapshot is None else await self._fetch(snapshot)

    async def _fetch(self, snapshot: Feed) -> FetchReport:
        feed_id = snapshot.id
        # 取数在事务之外进行：网络请求可能很慢，不能占着数据库连接与行锁。
        started_at = self._clock.now()
        t0 = time.perf_counter()
        entries: list[RawEntry] = []
        error: SourceError | None = None
        try:
            entries = await fetch_entries(snapshot, self._registry, self._gateway, self._timeout)
        except SourceError as exc:
            error = exc
        duration_ms = int((time.perf_counter() - t0) * 1000)
        finished_at = self._clock.now()

        # 状态更新、抓取记录、领域事件在同一个事务里提交。
        async with self._uow_factory() as uow:
            feed = await uow.feeds.get(feed_id, for_update=True)
            if feed is None:
                raise LookupError(f"Feed 不存在：{feed_id}")
            feed.begin_attempt()
            run_id = new_id()

            if error is None:
                digest = content_hash(entries, feed.kind)
                changed = feed.record_success(finished_at, digest)
                outcome = FetchOutcome.CHANGED if changed else FetchOutcome.UNCHANGED
                uow.add_event(
                    FeedFetched(
                        occurred_at=finished_at,
                        run_id=run_id,
                        feed_id=feed.id,
                        feed_slug=feed.slug,
                        source_id=feed.source_id,
                        source_slug=feed.source_slug,
                        kind=feed.kind,
                        item_type=feed.item_type,
                        captured_at=finished_at,
                        changed=changed,
                        entries=[_to_event_entry(e) for e in entries],
                    )
                )
            else:
                digest = None
                outcome = (
                    FetchOutcome.DRIFT if isinstance(error, ParseDrift) else FetchOutcome.FAILED
                )
                opened = feed.record_failure(finished_at, f"{type(error).__name__}: {error}")
                if opened:
                    uow.add_event(
                        FeedDegraded(
                            occurred_at=finished_at,
                            feed_id=feed.id,
                            feed_slug=feed.slug,
                            error=feed.last_error or "",
                            consecutive_failures=feed.breaker.consecutive_failures,
                            retry_at=feed.breaker.retry_at,
                        )
                    )

            await uow.runs.add(
                FetchRun(
                    id=run_id,
                    feed_id=feed.id,
                    started_at=started_at,
                    finished_at=finished_at,
                    outcome=outcome,
                    entry_count=len(entries),
                    duration_ms=duration_ms,
                    content_hash=digest,
                    error=feed.last_error,
                )
            )
            await uow.feeds.save(feed)
            await uow.commit()

        report = FetchReport(
            feed_slug=feed.slug,
            outcome=outcome,
            entry_count=len(entries),
            duration_ms=duration_ms,
            next_run_at=feed.next_run_at,
            error=feed.last_error,
        )
        log.info(
            "fetch %s outcome=%s entries=%d duration_ms=%d breaker=%s",
            report.feed_slug,
            report.outcome,
            report.entry_count,
            report.duration_ms,
            feed.breaker.state,
        )
        return report


async def fetch_entries(
    feed: Feed,
    registry: AdapterRegistry,
    gateway: HttpGateway,
    time_limit: timedelta,
) -> list[RawEntry]:
    """调用适配器取数并做统一校验。任何失败都以 SourceError 的形式抛出。"""
    adapter = registry.get(feed.adapter)
    try:
        async with asyncio.timeout(time_limit.total_seconds()), gateway.session(feed.slug) as http:
            raw = await adapter.fetch(feed.config, http)
    except SourceError:
        raise
    except TimeoutError as exc:
        raise SourceUnavailable(f"抓取超过总时限 {time_limit.total_seconds():.0f} 秒") from exc
    except Exception as exc:
        # 适配器里未预料到的异常，几乎都是响应结构变了导致的，按解析漂移处理，
        # 这样单个数据源的问题不会让工作进程崩溃。
        raise ParseDrift(f"适配器异常 {type(exc).__name__}: {exc}") from exc

    entries = prepare_entries(raw, feed.kind)
    if len(entries) < feed.min_entries:
        raise ParseDrift(f"只解析出 {len(entries)} 条，少于预期的 {feed.min_entries} 条")
    return entries


def _to_event_entry(entry: RawEntry) -> FetchedEntry:
    return FetchedEntry(
        external_id=entry.external_id,
        title=entry.title,
        url=entry.url,
        rank=entry.rank,
        heat=entry.heat,
        excerpt=entry.excerpt,
        author=entry.author,
        published_at=entry.published_at,
        extra=dict(entry.extra),
    )
