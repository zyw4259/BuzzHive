"""采集上下文的端口：用例依赖这些接口，适配器负责实现。"""

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import TracebackType
from typing import Any, Protocol, Self
from uuid import UUID

from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.errors import ParseDrift
from buzzhive.ingestion.domain.feed import Feed, FetchRun, SourceDef
from buzzhive.shared.events import DomainEvent

# ---------------------------------------------------------------- 出站 HTTP


@dataclass(frozen=True, slots=True)
class HttpResponse:
    url: str
    status: int
    content_type: str
    text: str

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except ValueError as exc:
            raise ParseDrift(f"响应不是合法的 JSON：{self.url}") from exc


class HttpClient(Protocol):
    """适配器眼中的 HTTP 客户端。

    实现方负责限速、超时、重试，并把失败翻译成领域错误：
    重试耗尽抛 SourceUnavailable，被拒绝抛 SourceRejected。
    因此适配器里只需要写「请求哪个地址、怎么解析」。
    """

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse: ...


class HttpGateway(Protocol):
    """为一次抓取提供 HTTP 客户端。

    之所以按 Feed 开会话：回放模式要按 Feed 取录像，录制模式要在会话结束时落盘。
    """

    def session(self, feed_slug: str) -> AbstractAsyncContextManager[HttpClient]: ...


# ---------------------------------------------------------------- 数据源插件


class SourceAdapter(Protocol):
    """数据源适配器：只负责取回并解析成 RawEntry，不关心调度、落库、重试。"""

    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]: ...


class AdapterRegistry(Protocol):
    def get(self, name: str) -> SourceAdapter:
        """按名字取适配器；不存在时抛 LookupError。"""
        ...


class Catalog(Protocol):
    """数据源目录：系统里有哪些数据源、哪些 Feed。"""

    def sources(self) -> Sequence[SourceDef]: ...


# ---------------------------------------------------------------- 持久化


@dataclass(frozen=True, slots=True)
class ClaimedFeed:
    id: UUID
    slug: str
    source_slug: str


@dataclass(frozen=True, slots=True)
class CatalogSyncResult:
    sources: int
    feeds_created: int
    feeds_updated: int
    feeds_retired: int


class FeedRepository(Protocol):
    async def get(self, feed_id: UUID, *, for_update: bool = False) -> Feed | None: ...

    async def get_by_slug(self, slug: str) -> Feed | None: ...

    async def claim_due(self, now: datetime, *, limit: int, lease: timedelta) -> list[ClaimedFeed]:
        """原子地领取到期的 Feed，并把它们的 next_run_at 推迟一个租期。

        多个调度器并发时不会领到同一个 Feed；领取后进程崩溃，租期过后会被重新领取。
        """
        ...

    async def save(self, feed: Feed) -> None: ...

    async def sync_catalog(
        self, source_defs: Sequence[SourceDef], now: datetime
    ) -> CatalogSyncResult: ...


class FetchRunRepository(Protocol):
    async def add(self, run: FetchRun) -> None: ...


class IngestionUnitOfWork(Protocol):
    """工作单元：一个事务边界。提交时，业务数据与领域事件一起落库（Outbox）。"""

    @property
    def feeds(self) -> FeedRepository: ...

    @property
    def runs(self) -> FetchRunRepository: ...

    def add_event(self, event: DomainEvent) -> None: ...

    async def commit(self) -> None: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


IngestionUowFactory = Callable[[], IngestionUnitOfWork]


# ---------------------------------------------------------------- 只读查询


@dataclass(frozen=True, slots=True)
class FeedStatus:
    """Feed 的运行状况，供运维界面展示。"""

    slug: str
    name: str
    source_slug: str
    source_name: str
    category: str
    section: str | None  # 平台内部的板块，与跨平台的领域 category 分开
    kind: str
    enabled: bool
    interval_sec: int
    breaker_state: str
    consecutive_failures: int
    next_run_at: datetime
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None


@dataclass(frozen=True, slots=True)
class FetchRunView:
    started_at: datetime
    outcome: str
    entry_count: int
    duration_ms: int
    error: str | None


class FeedStatusQuery(Protocol):
    async def list_status(self) -> list[FeedStatus]:
        """目录里全部 Feed 的运行状况，按目录顺序。"""
        ...

    async def recent_runs(self, feed_slug: str, limit: int) -> list[FetchRunView]: ...
