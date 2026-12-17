"""编辑上下文的端口。用例只认识这些接口，具体实现由组合根注入。"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import TracebackType
from typing import Any, Literal, Protocol, Self
from uuid import UUID

from buzzhive.editorial.domain.edition import Edition, Report, ReportInfo
from buzzhive.editorial.domain.material import Candidate
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.report import ReportDocument
from buzzhive.editorial.domain.scope import Scope, ScopeInfo
from buzzhive.shared.events import DomainEvent

# ---------------------------------------------------------------- 模型


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    prompt_tokens: int | None  # 对方没有报用量时为 None
    completion_tokens: int | None
    duration_ms: int
    truncated: bool  # 输出因为到了长度上限而被截断


class LanguageModel(Protocol):
    """大模型。系统里唯一和模型打交道的接口。"""

    @property
    def name(self) -> str:
        """模型名，记入生成记录。"""
        ...

    async def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int,
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        """让模型作答，要求它输出 JSON。

        输出是流式的：每收到一段，就用「到目前为止的全文」调用一次 on_text。
        失败时抛 ModelError 的子类（未配置、暂时不可用、被拒绝）。
        """
        ...


# ---------------------------------------------------------------- 排版


class ReportRenderer(Protocol):
    """排版：把一份整理好的文档排成 PDF。系统里唯一和排版引擎打交道的接口。"""

    def render(self, document: ReportDocument) -> Report:
        """排成 PDF 和第一页的预览图。

        这是一段纯计算（不读写网络和数据库），耗时在一秒以内；调用方把它放到线程里跑。
        同一份文档排两次，得到的字节相同。排不出来时抛 TypesettingError。
        """
        ...


# ---------------------------------------------------------------- 取材


class ProjectDocuments(Protocol):
    async def excerpts(self, names: Sequence[str]) -> Mapping[str, str]:
        """按 owner/repo 返回公开 README 摘录，缺失的仓库略过。"""
        ...


@dataclass(frozen=True, slots=True)
class Harvest:
    """窗口内的全部候选，以及取材的读数。"""

    feeds: int  # 范围内的榜单数
    snapshots: int  # 窗口内的榜单快照份数
    entries: int  # 窗口内出现过的条目数
    candidates: list[Candidate]  # 按窗口得分从高到低


class StorySource(Protocol):
    """素材的来源。实现是内容上下文门面之上的防腐层。"""

    async def scopes(self) -> list[ScopeInfo]:
        """全部可选的范围：全网、各领域、各平台。"""
        ...

    async def harvest(self, scope: Scope, period: Period, cutoff: datetime) -> Harvest:
        """刊期内、截至 cutoff 前的全部事件。"""
        ...

    async def coverage(
        self, scope: Scope, kind: EditionKind, windows: Sequence[tuple[datetime, datetime]]
    ) -> list[int]:
        """每个窗口内有多少条目在榜，用来判断那段时间有没有数据。"""
        ...


# ---------------------------------------------------------------- 持久化


class EditionRepository(Protocol):
    async def lock(self, scope_key: str, kind: EditionKind, period_key: str) -> None:
        """在当前事务里锁住这一期，使同一期的并发请求排队执行。"""
        ...

    async def add(self, edition: Edition) -> None: ...

    async def save(self, edition: Edition) -> None: ...

    async def attach_report(self, edition_id: UUID, report: Report, now: datetime) -> None:
        """存下这一版排好的报告。和发表在同一个事务里。"""
        ...

    async def get(self, edition_id: UUID, *, for_update: bool = False) -> Edition | None: ...

    async def find_active(
        self, scope_key: str, kind: EditionKind, period_key: str
    ) -> Edition | None:
        """这一期里还在排队或生成中的那一版。"""
        ...

    async def last_revision(self, scope_key: str, kind: EditionKind, period_key: str) -> int:
        """这一期已有的最大修订号；一版都没有时为 0。"""
        ...

    async def claim_next(self, now: datetime) -> Edition | None:
        """取出一条可以领取的刊期并锁住它（SKIP LOCKED）。没有则返回 None。"""
        ...

    async def count_requested_since(self, since: datetime) -> int:
        """自某一时刻以来请求生成的版数。"""
        ...


class EditorialUnitOfWork(Protocol):
    @property
    def editions(self) -> EditionRepository: ...

    def add_event(self, event: DomainEvent) -> None: ...

    async def commit(self) -> None: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


EditorialUowFactory = Callable[[], EditorialUnitOfWork]


class ProgressBoard(Protocol):
    """生成进度的写入端。每次写入是一个独立的小事务，页面经接口读到的就是它。"""

    async def post(
        self,
        edition_id: UUID,
        *,
        attempt: int,
        stage: str,
        progress: Mapping[str, Any],
        lease: timedelta,
    ) -> bool:
        """记下进度，并顺带把租期续到「现在 + lease」。

        attempt 是领取时的次数（栅栏令牌）：这一版若已被别的执行器重新领取、或已不在生成中，
        什么也不写并返回 False，调用方据此停手。
        """
        ...


# ---------------------------------------------------------------- 只读查询


@dataclass(frozen=True, slots=True)
class EditionBrief:
    """一版解读的摘要，用于列表。"""

    id: UUID
    scope_key: str
    scope_label: str
    kind: EditionKind
    period_key: str
    revision: int
    status: str
    final: bool
    headline: str | None
    lead: str | None
    writer: str | None
    model: str | None
    report: ReportInfo | None  # 排好的 PDF 的概况；没有发表的版本为空
    requested_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class ReportFile:
    """一份可以直接送给读者的 PDF。"""

    pdf: bytes
    scope_label: str
    kind: EditionKind
    period_key: str
    revision: int


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    status: str
    stage: str | None
    seq: int  # 每写一次进度加一，接口据此判断有没有变化
    progress: dict[str, Any]
    error: str | None


class EditionQuery(Protocol):
    async def get(self, edition_id: UUID) -> Edition | None: ...

    async def find(
        self, scope_key: str, kind: EditionKind, period_key: str, revision: int | None = None
    ) -> Edition | None:
        """某一期的某一版。不给修订号时取最新的一版（含排队与生成中的）。"""
        ...

    async def revisions(
        self, scope_key: str, kind: EditionKind, period_key: str
    ) -> list[EditionBrief]:
        """这一期的全部版本，新的在前。"""
        ...

    async def latest(
        self, scope_key: str, kind: EditionKind, period_keys: Sequence[str]
    ) -> dict[str, EditionBrief]:
        """这些档期各自最新的一版，按档期的键索引。没有版本的档期不在结果里。"""
        ...

    async def recent(self, limit: int) -> list[EditionBrief]:
        """最近发表的解读，各期只取最新的一版。"""
        ...

    async def progress(self, edition_id: UUID) -> ProgressSnapshot | None: ...

    async def report(self, edition_id: UUID) -> ReportFile | None:
        """这一版的 PDF。没有这一版、或它没有排好的报告时为 None。"""
        ...

    async def cover(self, edition_id: UUID) -> bytes | None:
        """这一版报告第一页的预览图（PNG）。"""
        ...
