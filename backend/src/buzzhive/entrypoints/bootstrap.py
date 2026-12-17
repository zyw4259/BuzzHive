"""组合根：全系统唯一同时看得见「端口」与「适配器」的地方。

在这里把具体实现注入用例，并完成事件订阅。REST、命令行、工作进程三种入口
都从同一个 Container 取用例，所以业务逻辑只有一份。
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.content.adapters.persistence.repositories import (
    SqlBoardQuery,
    SqlContentUnitOfWork,
    SqlWindowQuery,
)
from buzzhive.content.application.ingest_entries import CONSUMER as INGEST_CONSUMER
from buzzhive.content.application.ingest_entries import IngestEntries
from buzzhive.content.application.list_stories import ListStories
from buzzhive.content.application.ports import BoardQuery
from buzzhive.content.application.rolling_boards import RollingBoards
from buzzhive.content.application.window_stories import ListWindowStories
from buzzhive.content.events import ItemsIngested
from buzzhive.editorial.adapters.content_gateway import ContentStorySource
from buzzhive.editorial.adapters.github_readmes import GitHubReadmes
from buzzhive.editorial.adapters.llm.openai_compatible import OpenAICompatibleModel
from buzzhive.editorial.adapters.llm.unconfigured import UnconfiguredModel
from buzzhive.editorial.adapters.persistence.repositories import (
    SqlEditionQuery,
    SqlEditorialUnitOfWork,
    SqlProgressBoard,
)
from buzzhive.editorial.adapters.report.typst_renderer import TypstReportRenderer
from buzzhive.editorial.application.compose import Composer
from buzzhive.editorial.application.ports import (
    EditionQuery,
    LanguageModel,
    ReportRenderer,
    StorySource,
)
from buzzhive.editorial.application.request_edition import (
    BrowseShelf,
    ClaimEdition,
    RequestEdition,
)
from buzzhive.editorial.application.run_edition import DEFAULT_LEASE, RunEdition
from buzzhive.editorial.events import EditionPublished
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

log = logging.getLogger(__name__)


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
    list_stories: ListStories
    rolling: RollingBoards
    # 解读
    model: LanguageModel
    editorial_tz: ZoneInfo
    stories: StorySource
    request_edition: RequestEdition
    claim_edition: ClaimEdition
    run_edition: RunEdition
    browse_shelf: BrowseShelf
    # 只读查询
    feed_status: FeedStatusQuery
    boards: BoardQuery
    editions: EditionQuery
    # 事件
    bus: EventBus
    relay: OutboxRelay

    async def aclose(self) -> None:
        if isinstance(self.model, OpenAICompatibleModel):
            await self.model.aclose()
        await self.http.aclose()
        await self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    clock: Clock | None = None,
    gateway: HttpGateway | None = None,
    model: LanguageModel | None = None,
    renderer: ReportRenderer | None = None,
) -> Container:
    """组装整个应用。测试可以传入自己的引擎、时钟、HTTP 网关、模型或排版器来替换对应部分。"""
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
        host_intervals={"linux.do": 5.0},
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
    bus.register(ItemsIngested)  # 订阅方（持久的增量聚类）在后续阶段接入

    # 解读：内容上下文经门面提供素材，模型经端口注入
    bus.register(EditionPublished)  # 订阅方（为订阅生成简报）在后续阶段接入
    tz = ZoneInfo(settings.editorial_timezone)
    windows = SqlWindowQuery(engine)
    window_stories = ListWindowStories(windows)
    stories = ContentStorySource(window_stories, windows, tz)
    model = model or _build_model(settings)
    renderer = renderer or _build_renderer(settings)

    def editorial_uow() -> SqlEditorialUnitOfWork:
        return SqlEditorialUnitOfWork(engine)

    editions = SqlEditionQuery(engine)
    request_edition = RequestEdition(
        uow_factory=editorial_uow,
        stories=stories,
        clock=clock,
        tz=tz,
        daily_limit=settings.editorial_daily_limit,
    )

    boards = SqlBoardQuery(engine, clock)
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
        list_stories=ListStories(boards),
        rolling=RollingBoards(window_stories, clock),
        model=model,
        editorial_tz=tz,
        stories=stories,
        request_edition=request_edition,
        claim_edition=ClaimEdition(uow_factory=editorial_uow, clock=clock, lease=DEFAULT_LEASE),
        run_edition=RunEdition(
            uow_factory=editorial_uow,
            stories=stories,
            composer=Composer(model=model, tz=tz, max_tokens=settings.llm_max_output_tokens),
            renderer=renderer,
            progress=SqlProgressBoard(engine, clock),
            queries=editions,
            clock=clock,
            tz=tz,
            model_name=model.name or None,
            project_documents=GitHubReadmes(settings.http_user_agent)
            if settings.github_readmes and settings.http_mode == "live" and model.name
            else None,
        ),
        browse_shelf=BrowseShelf(stories=stories, queries=editions, clock=clock, tz=tz),
        feed_status=SqlFeedStatusQuery(engine),
        boards=boards,
        editions=editions,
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


def _build_renderer(settings: Settings) -> ReportRenderer:
    dirs = [Path(item.strip()) for item in settings.report_font_dirs.split(",") if item.strip()]
    renderer = TypstReportRenderer(font_paths=dirs)
    if renderer.missing_fonts():
        log.warning(
            "这台机器上没有找到中文字体，报告里的中文会显示成方框。"
            "把字体文件放进一个目录，并设置 BUZZHIVE_REPORT_FONT_DIRS 指向它"
        )
    return renderer


def _build_model(settings: Settings) -> LanguageModel:
    key = settings.llm_key
    if key is None:
        return UnconfiguredModel()
    return OpenAICompatibleModel(
        base_url=settings.llm_base_url.strip(),
        api_key=key,
        model=settings.llm_model.strip(),
        temperature=settings.llm_temperature,
        idle_timeout=settings.llm_idle_timeout_seconds,
        total_timeout=settings.llm_total_timeout_seconds,
        max_attempts=settings.llm_max_attempts,
        extra_headers=settings.llm_extra_headers,
        reasoning_effort=settings.llm_reasoning_effort,
    )
