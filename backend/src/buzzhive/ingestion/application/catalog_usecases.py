"""用例：同步数据源目录、领取到期的 Feed、预览某个 Feed。"""

from dataclasses import dataclass
from datetime import timedelta

from buzzhive.ingestion.application.fetch_feed import DEFAULT_FETCH_TIMEOUT, fetch_entries
from buzzhive.ingestion.application.ports import (
    AdapterRegistry,
    Catalog,
    CatalogSyncResult,
    ClaimedFeed,
    HttpGateway,
    IngestionUowFactory,
)
from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.feed import Feed, FeedDef
from buzzhive.shared.clock import Clock
from buzzhive.shared.ids import new_id

DEFAULT_LEASE = timedelta(minutes=5)


class SyncCatalog:
    """把目录（catalog.yaml）中的定义同步到数据库。

    目录是「有哪些数据源」的唯一事实来源；数据库保存运行状态和人工开关。
    同步是幂等的，每次进程启动都执行一遍。
    """

    def __init__(self, *, uow_factory: IngestionUowFactory, catalog: Catalog, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._catalog = catalog
        self._clock = clock

    async def execute(self) -> CatalogSyncResult:
        async with self._uow_factory() as uow:
            result = await uow.feeds.sync_catalog(self._catalog.sources(), self._clock.now())
            await uow.commit()
        return result


class ClaimDueFeeds:
    """调度的「取到期」一步：领取 next_run_at 已到的 Feed。"""

    def __init__(
        self,
        *,
        uow_factory: IngestionUowFactory,
        clock: Clock,
        lease: timedelta = DEFAULT_LEASE,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._lease = lease

    async def execute(self, limit: int) -> list[ClaimedFeed]:
        if limit <= 0:
            return []
        async with self._uow_factory() as uow:
            claimed = await uow.feeds.claim_due(self._clock.now(), limit=limit, lease=self._lease)
            await uow.commit()
        return claimed


@dataclass(frozen=True, slots=True)
class FeedPreview:
    feed: FeedDef
    entries: list[RawEntry]


class PreviewFeed:
    """直接按目录定义抓一次并返回结果，不读写数据库。

    用于开发适配器、录制样本、以及在没有数据库时验证数据源是否可用。
    """

    def __init__(
        self,
        *,
        catalog: Catalog,
        registry: AdapterRegistry,
        gateway: HttpGateway,
        clock: Clock,
    ) -> None:
        self._catalog = catalog
        self._registry = registry
        self._gateway = gateway
        self._clock = clock

    def feed_defs(self) -> list[tuple[str, FeedDef]]:
        return [(s.slug, f) for s in self._catalog.sources() for f in s.feeds]

    async def execute(self, feed_slug: str) -> FeedPreview:
        for source in self._catalog.sources():
            for feed_def in source.feeds:
                if feed_def.slug == feed_slug:
                    feed = _transient_feed(source.slug, feed_def, self._clock)
                    entries = await fetch_entries(
                        feed, self._registry, self._gateway, DEFAULT_FETCH_TIMEOUT
                    )
                    return FeedPreview(feed=feed_def, entries=entries)
        raise LookupError(f"目录中没有这个 Feed：{feed_slug}")


def _transient_feed(source_slug: str, feed_def: FeedDef, clock: Clock) -> Feed:
    return Feed(
        id=new_id(),
        source_id=new_id(),
        source_slug=source_slug,
        slug=feed_def.slug,
        name=feed_def.name,
        kind=feed_def.kind,
        item_type=feed_def.item_type,
        adapter=feed_def.adapter,
        config=feed_def.config,
        base_interval=feed_def.interval,
        current_interval=feed_def.interval,
        min_entries=feed_def.min_entries,
        enabled=True,
        next_run_at=clock.now(),
    )
