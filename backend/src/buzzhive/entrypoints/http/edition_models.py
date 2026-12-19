"""解读请求、响应及进度消息的公开格式。"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from buzzhive.editorial.domain.period import EditionKind


class ScopeOut(BaseModel):
    key: str  # all、category:tech、source:weibo
    kind: str  # all、category、source
    value: str | None
    label: str  # 全网、技术、微博
    category: str | None  # 平台所属的领域；全网为空
    sources: int  # 包含几个平台


class PeriodOut(BaseModel):
    kind: EditionKind
    key: str  # 2026-12-12 或 2026-W50
    label: str  # 2026年12月12日 星期六
    first_day: date
    last_day: date
    start: datetime
    end: datetime


class ReportOut(BaseModel):
    """排好的 PDF 报告。地址是相对路径，直接拿去当链接用。"""

    pages: int
    size: int  # 字节
    url: str  # 在浏览器里打开
    download_url: str  # 存成文件
    cover_url: str  # 第一页的预览图（PNG）


class EditionBriefOut(BaseModel):
    id: UUID
    scope_key: str
    scope_label: str
    kind: EditionKind
    period_key: str
    revision: int
    status: str  # queued、running、published、failed
    final: bool  # 档期结束后生成的才是定稿
    headline: str | None
    lead: str | None
    writer: str | None  # model 或 template
    model: str | None
    report: ReportOut | None  # 发表了的版本才有
    requested_at: datetime
    finished_at: datetime | None


class AppearanceOut(BaseModel):
    source_slug: str
    source_name: str
    feed_slug: str
    feed_name: str
    feed_kind: str
    category: str
    item_id: UUID
    title: str
    url: str
    excerpt: str | None
    best_rank: int | None  # 档期内的最高位次
    hours: float  # 档期内在榜的小时数
    label: str | None  # 平台自带的标记
    heat: float | None  # 平台自己的热度数值
    heat_label: str | None


class MaterialOut(BaseModel):
    ref: str  # S1、S2……正文里用它指回素材
    title: str
    heat: int  # 0 到 100：档期内的最高热度
    sources: int
    hours: float
    first_seen_at: datetime
    last_seen_at: datetime
    appearances: list[AppearanceOut]


class SectionOut(BaseModel):
    title: str
    kicker: str
    paragraphs: list[str]  # 文字里带 [S3] 这样的素材编号
    refs: list[str]  # 这一栏用到的素材，按出现的先后


class ContentOut(BaseModel):
    headline: str
    lead: str
    highlights: list[str]
    sections: list[SectionOut]
    watch: list[str]
    refs: list[str]  # 全文用到的素材


class SourceTallyOut(BaseModel):
    source_slug: str
    source_name: str
    category: str
    stories: int  # 档期内这个平台上的事件数
    selected: int  # 其中入选的件数


class RhythmPointOut(BaseModel):
    at: datetime  # 时间桶的起点
    stories: int  # 这段时间里新出现的事件数


class StatsOut(BaseModel):
    feeds: int
    sources: int
    snapshots: int
    entries: int
    stories: int
    multi_source: int
    selected: int
    by_source: list[SourceTallyOut]
    rhythm: list[RhythmPointOut]  # 不含空桶
    bucket_seconds: int
    carried: int  # 档期开始时已经在榜上的事件数，不计入 rhythm


class UsageOut(BaseModel):
    calls: int
    prompt_tokens: int
    completion_tokens: int
    duration_ms: int


class PreviewSectionOut(BaseModel):
    title: str = ""
    kicker: str = ""
    paragraphs: list[str] = []


class PreviewOut(BaseModel):
    """模型写到一半的稿件。没写到的部分是空的。"""

    headline: str = ""
    lead: str = ""
    highlights: list[str] = []
    sections: list[PreviewSectionOut] = []
    watch: list[str] = []


class ProgressOut(BaseModel):
    """生成进度。SSE 推送的每条消息也是这个结构。"""

    status: str
    stage: str | None  # gather、select、write、review、typeset
    seq: int
    steps: dict[str, dict[str, Any]]  # 各步的读数
    preview: PreviewOut | None
    note: str | None
    elapsed_ms: int | None
    error: str | None


class EditionOut(BaseModel):
    id: UUID
    scope_key: str
    scope_label: str
    period: PeriodOut
    revision: int
    status: str
    final: bool
    cutoff: datetime | None  # 素材截至
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    writer: str | None
    model: str | None
    prompt_version: str | None
    usage: UsageOut | None
    notes: list[str]  # 校对提醒与降级原因
    error: str | None
    report: ReportOut | None  # 排好的 PDF；发表了才有
    content: ContentOut | None
    materials: list[MaterialOut]
    stats: StatsOut | None
    progress: ProgressOut | None  # 只在排队或生成中时有
    revisions: list[EditionBriefOut]  # 这一期的全部版本，新的在前


class SlotOut(BaseModel):
    period: PeriodOut
    entries: int  # 那段时间在榜的条目数；0 表示没有数据
    closed: bool
    edition: EditionBriefOut | None


class ShelfOut(BaseModel):
    scope: ScopeOut
    daily: list[SlotOut]  # 由远到近，最后一格是今天
    weekly: list[SlotOut]


class EditorialOut(BaseModel):
    model: str | None  # 已配置的模型名；没有配置时为空，解读退回规则模板
    timezone: str
    today: PeriodOut
    this_week: PeriodOut
    scopes: list[ScopeOut]


class EditionRequestIn(BaseModel):
    scope: str = "all"
    kind: EditionKind
    period: str
