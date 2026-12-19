"""组装进程需要的服务。资源由创建它的进程关闭，注入的资源由调用方持有。"""

from contextlib import AsyncExitStack
from functools import cached_property

from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.content.events import ItemsIngested
from buzzhive.content.module import Content, ingest_feed
from buzzhive.editorial.application.ports import LanguageModel, ReportRenderer
from buzzhive.editorial.events import EditionPublished
from buzzhive.editorial.module import Editorial
from buzzhive.ingestion.application.ports import HttpGateway
from buzzhive.ingestion.events import FeedDegraded, FeedFetched
from buzzhive.ingestion.module import Feeds, Sources
from buzzhive.platform.db import create_engine
from buzzhive.platform.outbox import OutboxRelay, Subscription
from buzzhive.platform.settings import Settings
from buzzhive.shared.clock import Clock, SystemClock


class Container:
    def __init__(
        self,
        settings: Settings,
        *,
        engine: AsyncEngine | None = None,
        clock: Clock | None = None,
        gateway: HttpGateway | None = None,
        model: LanguageModel | None = None,
        renderer: ReportRenderer | None = None,
    ) -> None:
        self.settings = settings
        self.clock = clock or SystemClock()
        self._engine = engine
        self._gateway = gateway
        self._model = model
        self._renderer = renderer
        self._resources = AsyncExitStack()

    @cached_property
    def engine(self) -> AsyncEngine:
        if self._engine is not None:
            return self._engine
        engine = create_engine(self.settings.database_url)
        self._resources.push_async_callback(engine.dispose)
        return engine

    @cached_property
    def sources(self) -> Sources:
        return Sources(self.settings, self.clock, self._resources, self._gateway)

    @cached_property
    def feeds(self) -> Feeds:
        return Feeds(self.engine, self.sources, self.clock)

    @cached_property
    def content(self) -> Content:
        return Content(self.engine, self.clock)

    @cached_property
    def editorial(self) -> Editorial:
        return Editorial(
            self.engine,
            self.settings,
            self.clock,
            self._resources,
            self.content.window_stories,
            self.content.windows,
            model=self._model,
            renderer=self._renderer,
        )

    @cached_property
    def relay(self) -> OutboxRelay:
        return OutboxRelay(
            engine=self.engine,
            clock=self.clock,
            routes={
                FeedFetched.event_type: Subscription("content.ingest_entries", ingest_feed),
                FeedDegraded.event_type: None,
                ItemsIngested.event_type: None,
                EditionPublished.event_type: None,
            },
        )

    async def aclose(self) -> None:
        await self._resources.aclose()
