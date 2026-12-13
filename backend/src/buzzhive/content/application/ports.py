"""内容上下文的端口。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import TracebackType
from typing import Any, Protocol, Self
from uuid import UUID

from buzzhive.content.domain.normalize import ItemDraft
from buzzhive.shared.events import DomainEvent
from buzzhive.shared.types import ItemType


@dataclass(frozen=True, slots=True)
class UpsertedItem:
    id: UUID
    external_id: str
    inserted: bool  # True 表示首次入库，False 表示更新了已有条目


@dataclass(frozen=True, slots=True)
class BoardRow:
    item_id: UUID
    rank: int | None
    heat: float | None


class ItemRepository(Protocol):
    async def upsert_many(
        self,
        source_id: UUID,
        item_type: ItemType,
        drafts: Sequence[ItemDraft],
        seen_at: datetime,
    ) -> list[UpsertedItem]:
        """按 (source_id, external_id) 写入或更新。重复执行结果相同（幂等）。"""
        ...


class BoardRepository(Protocol):
    async def touch_entries(
        self, feed_id: UUID, rows: Sequence[BoardRow], seen_at: datetime
    ) -> None:
        """更新条目在某 Feed 上的在榜记录：首次与最后在榜时间、最高位次。"""
        ...

    async def add_snapshot(
        self, feed_id: UUID, captured_at: datetime, rows: Sequence[BoardRow]
    ) -> None:
        """写入一份完整的榜单快照。同一时刻重复写入无副作用。"""
        ...


class ContentUnitOfWork(Protocol):
    @property
    def items(self) -> ItemRepository: ...

    @property
    def boards(self) -> BoardRepository: ...

    def add_event(self, event: DomainEvent) -> None: ...

    async def claim_event(self, consumer: str, event_id: UUID) -> bool: ...

    async def commit(self) -> None: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


ContentUowFactory = Callable[[], ContentUnitOfWork]


# ---------------------------------------------------------------- 只读查询


@dataclass(frozen=True, slots=True)
class FeedInfo:
    id: UUID
    slug: str
    name: str
    kind: str
    item_type: str
    source_slug: str
    source_name: str
    source_homepage: str
    category: str
    heat_label: str | None  # 热度数值的含义；没有热度数值的 Feed 为 None


@dataclass(frozen=True, slots=True)
class BoardEntry:
    item_id: UUID
    rank: int | None
    previous_rank: int | None  # 在上一份快照里的位次；不在上一份快照里则为 None
    title: str
    url: str
    canonical_url: str  # 规范化之后的链接，事件聚合时用来比对
    heat: float | None
    excerpt: str | None
    author: str | None
    published_at: datetime | None
    first_seen_at: datetime
    best_rank: int | None
    extra: dict[str, Any]
    hours: float | None = None  # 滚动榜内的有效在榜时长


@dataclass(frozen=True, slots=True)
class BoardView:
    feed: FeedInfo
    # 以下三个时刻只对榜单型有意义：这份快照、它的前一份、它的后一份。没有则为 None。
    captured_at: datetime | None
    previous_captured_at: datetime | None
    next_captured_at: datetime | None
    entries: list[BoardEntry]


@dataclass(frozen=True, slots=True)
class TimelineBucket:
    at: datetime  # 时间桶的起点
    feeds: int  # 这段时间里内容发生过变化的 Feed 数
    changes: int  # 这段时间里的变化次数（各 Feed 合计）
    new_items: int  # 这段时间里新上榜的条目数


@dataclass(frozen=True, slots=True)
class SearchHit:
    item_id: UUID
    title: str
    url: str
    excerpt: str | None
    feed_slug: str
    feed_name: str
    source_name: str
    category: str
    first_seen_at: datetime
    last_seen_at: datetime
    best_rank: int | None


class BoardQuery(Protocol):
    async def board(
        self, feed_slug: str, *, at: datetime | None = None, limit: int = 50
    ) -> BoardView | None:
        """某个 Feed 的榜单。给出 at 则返回该时刻的榜单（时光机）。Feed 不存在返回 None。"""
        ...

    async def wall(self, *, at: datetime | None = None, limit: int = 10) -> list[BoardView]:
        """各平台的全站榜单，用于总览与主榜合并，不含板块分榜。"""
        ...

    async def timeline(
        self, *, since: datetime, bucket: timedelta, feed_slug: str | None = None
    ) -> list[TimelineBucket] | None:
        """变化时间线：自 since 起按固定时长分桶，只返回有变化的桶。

        默认与总览范围一致。给出 feed_slug 则只看这一个 Feed；该 Feed 不存在返回 None。
        """
        ...

    async def search(self, query: str, *, limit: int = 30) -> list[SearchHit]:
        """按标题或摘要里的文字查找收录过的条目，最近在榜的排在前面。"""
        ...


# ---------------------------------------------------------------- 一段时间窗口内的条目


@dataclass(frozen=True, slots=True)
class RankSpan:
    """一次观测支持的位次区间 [start, end)；末次观测可能只有一个时点。"""

    start: datetime
    end: datetime
    rank: int


@dataclass(frozen=True, slots=True)
class WindowEntry:
    """一个条目在某个榜单上、某段时间窗口内的表现。"""

    feed: FeedInfo
    item_id: UUID
    title: str
    url: str
    canonical_url: str
    excerpt: str | None
    published_at: datetime | None
    extra: dict[str, Any]
    best_rank: int | None  # 窗口内的最高位次；流型没有位次
    peak_heat: float | None  # 窗口内平台热度的峰值
    seen_from: datetime  # 窗口内最早在榜的时刻
    seen_to: datetime  # 窗口内最晚在榜的时刻
    spans: tuple[RankSpan, ...] = ()  # 流型没有位次区间
    author: str | None = None

    @property
    def present_seconds(self) -> float:
        return sum((span.end - span.start).total_seconds() for span in self.spans)


@dataclass(frozen=True, slots=True)
class WindowScan:
    feeds: list[FeedInfo]  # 范围内的 Feed，按目录顺序
    snapshots: int  # 窗口内写下的榜单快照份数
    entries: list[WindowEntry]


class WindowQuery(Protocol):
    async def feeds(
        self, *, category: str | None = None, source: str | None = None
    ) -> list[FeedInfo]:
        """范围内参与主榜的 Feed（不含板块分榜），按目录顺序。"""
        ...

    async def scan(
        self,
        *,
        start: datetime,
        end: datetime,
        category: str | None = None,
        source: str | None = None,
        cadence: str | None = None,
        feed_slug: str | None = None,
    ) -> WindowScan:
        """[start, end) 内各榜单上出现过的条目。category、source 用来限定范围，都不给即全部。

        榜单型：窗口内在榜的条目，位次取窗口内的最高位次；窗口开始那一刻的榜单
        （开始之前最近的一份快照）也算在内。流型：窗口内第一次见到的条目。
        仅显式指定 feed_slug 时查询该榜（包括板块分榜），否则与主榜一样不含板块分榜。
        """
        ...

    async def coverage(
        self,
        windows: Sequence[tuple[datetime, datetime]],
        *,
        category: str | None = None,
        source: str | None = None,
        cadence: str | None = None,
    ) -> list[int]:
        """每个窗口内在榜的条目数，顺序与 windows 一致。用来判断某一天、某一周有没有数据。"""
        ...
