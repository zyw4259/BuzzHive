"""采集模块。目录、预览和录制可脱离数据库使用。"""

from contextlib import AsyncExitStack
from functools import cached_property

from sqlalchemy.ext.asyncio import AsyncEngine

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
from buzzhive.ingestion.application.ports import FeedStatusQuery, HttpGateway
from buzzhive.platform.settings import Settings
from buzzhive.shared.clock import Clock


class Sources:
    def __init__(
        self,
        settings: Settings,
        clock: Clock,
        resources: AsyncExitStack,
        gateway: HttpGateway | None,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._resources = resources
        self._gateway = gateway
        self.registry = builtin_registry()
        self.catalog = YamlCatalog.builtin()
        self.cassettes = CassetteStore(settings.cassette_dir)
        unknown = self.catalog.adapter_names() - set(self.registry.names())
        if unknown:
            raise CatalogError(f"目录引用了未注册的适配器：{sorted(unknown)}")

    @cached_property
    def http(self) -> HttpxClient:
        settings = self._settings
        client = HttpxClient(
            user_agent=settings.http_user_agent,
            timeout_seconds=settings.http_timeout_seconds,
            max_attempts=settings.http_max_attempts,
            rate_per_second=settings.http_rate_per_second,
            burst=settings.http_burst,
            host_intervals={"linux.do": 5.0},
        )
        self._resources.push_async_callback(client.aclose)
        return client

    @cached_property
    def gateway(self) -> HttpGateway:
        if self._gateway is not None:
            return self._gateway
        match self._settings.http_mode:
            case "live":
                return LiveHttpGateway(self.http)
            case "replay":
                return ReplayHttpGateway(self.cassettes)
            case "record":
                return RecordingHttpGateway(self.http, self.cassettes, self._clock)

    def preview(self, *, record: bool = False) -> PreviewFeed:
        gateway = (
            RecordingHttpGateway(self.http, self.cassettes, self._clock) if record else self.gateway
        )
        return PreviewFeed(
            catalog=self.catalog, registry=self.registry, gateway=gateway, clock=self._clock
        )


class Feeds:
    def __init__(self, engine: AsyncEngine, sources: Sources, clock: Clock) -> None:
        self._engine = engine
        self._sources = sources
        self._clock = clock
        self.status: FeedStatusQuery = SqlFeedStatusQuery(engine)
        self.sync = SyncCatalog(uow_factory=self._uow, catalog=sources.catalog, clock=clock)
        self.claim = ClaimDueFeeds(uow_factory=self._uow, clock=clock)

    def _uow(self) -> SqlIngestionUnitOfWork:
        return SqlIngestionUnitOfWork(self._engine)

    @cached_property
    def fetch(self) -> FetchFeed:
        return FetchFeed(
            uow_factory=self._uow,
            registry=self._sources.registry,
            gateway=self._sources.gateway,
            clock=self._clock,
        )
