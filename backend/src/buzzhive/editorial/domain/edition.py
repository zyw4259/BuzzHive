"""刊期：某个范围、某个档期的一篇解读（聚合根）。见设计文档 6.5 节。

一期可以有多版（修订号递增）；发表后不可变，重新生成得到新的一版。
刊期同时是生成任务：排队、被执行器领取、发表或失败，状态都在这个对象上。
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Self
from uuid import UUID

from buzzhive.editorial.domain.draft import Draft
from buzzhive.editorial.domain.material import Dossier, Material, WindowStats
from buzzhive.editorial.domain.period import Period
from buzzhive.editorial.domain.scope import Scope

MAX_ATTEMPTS = 3  # 一版至多被领取几次：进程反复崩溃时不会无限重跑


class EditionStatus(StrEnum):
    QUEUED = "queued"  # 排队中
    RUNNING = "running"  # 生成中
    PUBLISHED = "published"  # 已发表
    FAILED = "failed"  # 没有生成出来


class Writer(StrEnum):
    MODEL = "model"
    TEMPLATE = "template"  # 规则模板写的简版


@dataclass(frozen=True, slots=True)
class Usage:
    """模型的用量。模板撰写时全为零。"""

    calls: int = 0  # 调了几次模型（含重写）
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_ms: int = 0  # 模型调用合计耗时

    def add(
        self, *, prompt_tokens: int | None, completion_tokens: int | None, duration_ms: int
    ) -> Usage:
        return Usage(
            calls=self.calls + 1,
            prompt_tokens=self.prompt_tokens + (prompt_tokens or 0),
            completion_tokens=self.completion_tokens + (completion_tokens or 0),
            duration_ms=self.duration_ms + duration_ms,
        )


@dataclass(frozen=True, slots=True)
class ReportInfo:
    """一份排好版的报告的概况：几页、多大、用的哪一版版式。"""

    pages: int
    size: int  # PDF 的字节数
    layout: str


@dataclass(frozen=True, slots=True)
class Report:
    """排好版的成品：PDF，加上第一页的预览图。发表之后不再改。"""

    pdf: bytes
    cover: bytes  # 第一页（PNG），页面上当缩略图用
    pages: int
    layout: str  # 版式的版本

    @property
    def info(self) -> ReportInfo:
        return ReportInfo(pages=self.pages, size=len(self.pdf), layout=self.layout)


@dataclass(frozen=True, slots=True)
class Manuscript:
    """撰写这一步的全部产出：稿件，以及它是怎么写出来的。"""

    draft: Draft
    writer: Writer
    model: str | None  # 模型名；模板撰写时为 None
    prompt_version: str
    usage: Usage
    notes: tuple[str, ...]  # 校对提醒与降级原因，页面上看得到


class EditionStateError(Exception):
    """在当前状态下不能做这个操作。"""


@dataclass(slots=True)
class Edition:
    id: UUID
    scope: Scope
    scope_label: str
    period: Period
    revision: int
    requested_at: datetime
    status: EditionStatus = EditionStatus.QUEUED
    attempts: int = 0
    lease_until: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # 成品
    cutoff: datetime | None = None  # 素材截至
    final: bool = False  # 档期结束之后生成的才是定稿
    draft: Draft | None = None
    materials: tuple[Material, ...] = ()
    stats: WindowStats | None = None
    report: ReportInfo | None = None  # 排好的 PDF 的概况；PDF 本身另存
    # 生成记录
    writer: Writer | None = None
    model: str | None = None
    prompt_version: str | None = None
    usage: Usage | None = None
    notes: tuple[str, ...] = field(default=())
    error: str | None = None

    @classmethod
    def request(
        cls,
        *,
        id: UUID,
        scope: Scope,
        scope_label: str,
        period: Period,
        revision: int,
        now: datetime,
    ) -> Self:
        return cls(
            id=id,
            scope=scope,
            scope_label=scope_label,
            period=period,
            revision=revision,
            requested_at=now,
        )

    @property
    def active(self) -> bool:
        """是否还在排队或生成中。"""
        return self.status in (EditionStatus.QUEUED, EditionStatus.RUNNING)

    def claimable(self, now: datetime) -> bool:
        """执行器能不能领取：排队中，或者生成中但租期已过（上一个执行器多半已经崩溃）。"""
        if self.status is EditionStatus.QUEUED:
            return True
        return (
            self.status is EditionStatus.RUNNING
            and self.lease_until is not None
            and self.lease_until <= now
        )

    def claim(self, now: datetime, lease: timedelta) -> None:
        """被执行器领取。已经领取过太多次的直接判为失败，不再重跑。"""
        if not self.claimable(now):
            raise EditionStateError(f"这一版现在不能领取：{self.status}")
        if self.attempts >= MAX_ATTEMPTS:
            self.fail(now, f"已经尝试 {self.attempts} 次仍未完成")
            return
        self.status = EditionStatus.RUNNING
        self.attempts += 1
        self.lease_until = now + lease
        self.started_at = self.started_at or now

    def publish(
        self, now: datetime, dossier: Dossier, manuscript: Manuscript, report: ReportInfo
    ) -> None:
        """发表：稿件、素材和排好的报告一起定下来。没有排好版的不能发表。"""
        if self.status is not EditionStatus.RUNNING:
            raise EditionStateError(f"只有生成中的一版才能发表：{self.status}")
        self.status = EditionStatus.PUBLISHED
        self.finished_at = now
        self.lease_until = None
        self.cutoff = dossier.cutoff
        self.final = dossier.final
        self.draft = manuscript.draft
        self.materials = dossier.materials
        self.stats = dossier.stats
        self.report = report
        self.writer = manuscript.writer
        self.model = manuscript.model
        self.prompt_version = manuscript.prompt_version
        self.usage = manuscript.usage
        self.notes = manuscript.notes
        self.error = None

    def fail(self, now: datetime, error: str) -> None:
        if not self.active:
            raise EditionStateError(f"这一版已经结束：{self.status}")
        self.status = EditionStatus.FAILED
        self.finished_at = now
        self.lease_until = None
        self.error = error

    def release(self, now: datetime, error: str) -> None:
        """执行中出了意外：放回队列等下一次领取；次数用完了就判为失败。"""
        if self.status is not EditionStatus.RUNNING:
            raise EditionStateError(f"只有生成中的一版才能放回队列：{self.status}")
        if self.attempts >= MAX_ATTEMPTS:
            self.fail(now, error)
            return
        self.status = EditionStatus.QUEUED
        self.lease_until = None
        self.error = error
