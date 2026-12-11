"""组合根：全系统唯一同时看得见「端口」与「适配器」的地方。

在这里把具体实现注入用例，并完成事件订阅。REST、命令行、工作进程三种入口
都从同一个 Container 取用例，所以业务逻辑只有一份。
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.content.adapters.persistence.repositories import SqlBoardQuery, SqlContentUnitOfWork
from buzzhive.content.application.ingest_entries import CONSUMER as INGEST_CONSUMER
from buzzhive.content.application.ingest_entries import IngestEntries
from buzzhive.content.application.ports import BoardQuery
from buzzhive.content.events import ItemsIngested
from buzzhive.ingestion.adapters.catalog import CatalogError, YamlCatalog
from buzzhive.ingestion.adapters.http.cassette import (
    CassetteStore,
    RecordingHttpGateway,
    ReplayHttpGateway,
)
from buzzhive.ingestion.adapters.http.httpx_client import HttpxClient, LiveHttpGateway
from buzzhive.ingestion.adapters.persistence.repositories import (
    SqlFeedStatusQuery,
    SqlIngestionUnitOfWork,
)
from buzzhive.ingestion.adapters.sources.registry import builtin_registry
from buzzhive.ingestion.application.catalog_usecases import ClaimDueFeeds, PreviewFeed, SyncCatalog
from buzzhive.ingestion.application.fetch_feed import FetchFeed
from buzzhive.ingestion.application.ports import (
    AdapterRegistry,
    Catalog,
    FeedStatusQuery,
    HttpGateway,
    IngestionUowFactory,
)
from buzzhive.ingestion.events import FeedDegraded, FeedFetched
from buzzhive.platform.db import create_engine
from buzzhive.platform.outbox import EventBus, OutboxRelay
from buzzhive.platform.settings import Settings
from buzzhive.shared.clock import Clock, SystemClock


@dataclass(slots=True)
class Container:
    settings: Settings
    engine: AsyncEngine
    clock: Clock
    catalog: Catalog
    registry: AdapterRegistry
    http: HttpxClient
    gateway: HttpGateway
    ingestion_uow: IngestionUowFactory
    # 用例
    sync_catalog: SyncCatalog
    claim_due_feeds: ClaimDueFeeds
    fetch_feed: FetchFeed
    preview_feed: PreviewFeed
    # 只读查询
    feed_status: FeedStatusQuery
    boards: BoardQuery
    # 事件
    bus: EventBus
    relay: OutboxRelay

    async def aclose(self) -> None:
        await self.http.aclose()
        await self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    clock: Clock | None = None,
    gateway: HttpGateway | None = None,
) -> Container:
    """组装整个应用。测试可以传入自己的引擎、时钟或 HTTP 网关来替换对应部分。"""
    clock = clock or SystemClock()
    engine = engine or create_engine(settings.database_url)

    registry = builtin_registry()
    catalog = YamlCatalog.builtin()
    unknown = catalog.adapter_names() - set(registry.names())
    if unknown:
        raise CatalogError(f"目录引用了未注册的适配器：{sorted(unknown)}")

    http = HttpxClient(
        user_agent=settings.http_user_agent,
        timeout_seconds=settings.http_timeout_seconds,
        max_attempts=settings.http_max_attempts,
        rate_per_second=settings.http_rate_per_second,
        burst=settings.http_burst,
    )
    if gateway is None:
        gateway = _build_gateway(settings, http, clock)

    def ingestion_uow() -> SqlIngestionUnitOfWork:
        return SqlIngestionUnitOfWork(engine)

    def content_uow() -> SqlContentUnitOfWork:
        return SqlContentUnitOfWork(engine)

    # 事件订阅：采集 --FeedFetched--> 内容
    ingest_entries = IngestEntries(uow_factory=content_uow)
    bus = EventBus()
    bus.subscribe(FeedFetched, INGEST_CONSUMER, ingest_entries.handle)
    bus.register(FeedDegraded)  # 订阅方（管理员告警）在后续阶段接入
    bus.register(ItemsIngested)  # 订阅方（事件聚合）在后续阶段接入

    return Container(
        settings=settings,
        engine=engine,
        clock=clock,
        catalog=catalog,
        registry=registry,
        http=http,
        gateway=gateway,
        ingestion_uow=ingestion_uow,
        sync_catalog=SyncCatalog(uow_factory=ingestion_uow, catalog=catalog, clock=clock),
        claim_due_feeds=ClaimDueFeeds(uow_factory=ingestion_uow, clock=clock),
        fetch_feed=FetchFeed(
            uow_factory=ingestion_uow, registry=registry, gateway=gateway, clock=clock
        ),
        preview_feed=PreviewFeed(catalog=catalog, registry=registry, gateway=gateway, clock=clock),
        feed_status=SqlFeedStatusQuery(engine),
        boards=SqlBoardQuery(engine, clock),
        bus=bus,
        relay=OutboxRelay(engine=engine, bus=bus, clock=clock),
    )


def _build_gateway(settings: Settings, http: HttpxClient, clock: Clock) -> HttpGateway:
    store = CassetteStore(settings.cassette_dir)
    match settings.http_mode:
        case "live":
            return LiveHttpGateway(http)
        case "replay":
            return ReplayHttpGateway(store)
        case "record":
            return RecordingHttpGateway(http, store, clock)
