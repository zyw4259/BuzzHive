"""编辑上下文的仓储、工作单元、进度板与只读查询（SQLAlchemy Core 实现）。

刊期在库里是一行加几个 JSONB 文档，排好的 PDF 另存一张表；这里手写「行 ↔ 领域对象」的
转换（数据映射器），领域对象因此不认识数据库。
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from buzzhive.editorial.adapters.persistence.tables import edition_reports, editions
from buzzhive.editorial.application.ports import EditionBrief, ProgressSnapshot, ReportFile
from buzzhive.editorial.domain.draft import Draft, Section
from buzzhive.editorial.domain.edition import (
    Edition,
    EditionStatus,
    Report,
    ReportInfo,
    Usage,
    Writer,
)
from buzzhive.editorial.domain.material import (
    Appearance,
    Candidate,
    Material,
    SourceTally,
    WindowStats,
)
from buzzhive.editorial.domain.period import EditionKind, Period
from buzzhive.editorial.domain.scope import Scope
from buzzhive.platform.uow import SqlUnitOfWork
from buzzhive.shared.clock import Clock

_ACTIVE = (EditionStatus.QUEUED.value, EditionStatus.RUNNING.value)


class SqlEditionRepository:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def lock(self, scope_key: str, kind: EditionKind, period_key: str) -> None:
        # 事务级的咨询锁：同一期的并发请求在这里排队，事务结束自动释放
        await self._conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"edition:{scope_key}:{kind.value}:{period_key}"},
        )

    async def add(self, edition: Edition) -> None:
        await self._conn.execute(insert(editions).values(_to_row(edition)))

    async def save(self, edition: Edition) -> None:
        row = _to_row(edition)
        row.pop("id")
        await self._conn.execute(update(editions).where(editions.c.id == edition.id).values(row))

    async def attach_report(self, edition_id: UUID, report: Report, now: datetime) -> None:
        await self._conn.execute(
            insert(edition_reports).values(
                edition_id=edition_id, pdf=report.pdf, cover=report.cover, created_at=now
            )
        )

    async def get(self, edition_id: UUID, *, for_update: bool = False) -> Edition | None:
        stmt = select(editions).where(editions.c.id == edition_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._conn.execute(stmt)).first()
        return None if row is None else _to_edition(row)

    async def find_active(
        self, scope_key: str, kind: EditionKind, period_key: str
    ) -> Edition | None:
        row = (
            await self._conn.execute(
                select(editions)
                .where(*_of(scope_key, kind, period_key), editions.c.status.in_(_ACTIVE))
                .order_by(editions.c.revision.desc())
                .limit(1)
            )
        ).first()
        return None if row is None else _to_edition(row)

    async def last_revision(self, scope_key: str, kind: EditionKind, period_key: str) -> int:
        stmt = select(func.coalesce(func.max(editions.c.revision), 0)).where(
            *_of(scope_key, kind, period_key)
        )
        return (await self._conn.execute(stmt)).scalar_one()

    async def claim_next(self, now: datetime) -> Edition | None:
        row = (
            await self._conn.execute(
                select(editions)
                .where(
                    or_(
                        editions.c.status == EditionStatus.QUEUED.value,
                        (editions.c.status == EditionStatus.RUNNING.value)
                        & (editions.c.lease_until <= now),
                    )
                )
                .order_by(editions.c.requested_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).first()
        return None if row is None else _to_edition(row)

    async def count_requested_since(self, since: datetime) -> int:
        stmt = select(func.count()).where(editions.c.requested_at >= since)
        return (await self._conn.execute(stmt)).scalar_one()


class SqlEditorialUnitOfWork(SqlUnitOfWork):
    _editions: SqlEditionRepository

    def _bind(self, conn: AsyncConnection) -> None:
        self._editions = SqlEditionRepository(conn)

    @property
    def editions(self) -> SqlEditionRepository:
        return self._editions


class SqlProgressBoard:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    async def post(
        self,
        edition_id: UUID,
        *,
        attempt: int,
        stage: str,
        progress: Mapping[str, Any],
        lease: timedelta,
    ) -> bool:
        # 只在这一版仍归这次领取所有时写：已经被判失败、或被别人接手（领取次数变了）之后，
        # 迟到的进度不该再出现，更不该把别人的租期改掉
        async with self._engine.begin() as conn:
            result = await conn.execute(
                update(editions)
                .where(
                    editions.c.id == edition_id,
                    editions.c.status == EditionStatus.RUNNING.value,
                    editions.c.attempts == attempt,
                )
                .values(
                    stage=stage,
                    progress=dict(progress),
                    progress_seq=editions.c.progress_seq + 1,
                    lease_until=self._clock.now() + lease,
                )
            )
            return result.rowcount > 0


# ---------------------------------------------------------------- 只读查询

_BRIEF_COLUMNS = (
    editions.c.id,
    editions.c.scope,
    editions.c.scope_label,
    editions.c.kind,
    editions.c.period_key,
    editions.c.revision,
    editions.c.status,
    editions.c.final,
    editions.c.content["headline"].astext.label("headline"),
    editions.c.content["lead"].astext.label("lead"),
    editions.c.writer,
    editions.c.model,
    editions.c.report,
    editions.c.requested_at,
    editions.c.finished_at,
)
# 一期里「最新的一版」：没生成出来的那些版本排在后面，其余按修订号从新到旧
_NEWEST_FIRST = ((editions.c.status == EditionStatus.FAILED.value), editions.c.revision.desc())


class SqlEditionQuery:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get(self, edition_id: UUID) -> Edition | None:
        async with self._engine.connect() as conn:
            row = (await conn.execute(select(editions).where(editions.c.id == edition_id))).first()
            return None if row is None else _to_edition(row)

    async def find(
        self, scope_key: str, kind: EditionKind, period_key: str, revision: int | None = None
    ) -> Edition | None:
        stmt = select(editions).where(*_of(scope_key, kind, period_key))
        if revision is not None:
            stmt = stmt.where(editions.c.revision == revision)
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt.order_by(*_NEWEST_FIRST).limit(1))).first()
            return None if row is None else _to_edition(row)

    async def revisions(
        self, scope_key: str, kind: EditionKind, period_key: str
    ) -> list[EditionBrief]:
        stmt = (
            select(*_BRIEF_COLUMNS)
            .where(*_of(scope_key, kind, period_key))
            .order_by(editions.c.revision.desc())
        )
        async with self._engine.connect() as conn:
            return [_to_brief(row) for row in await conn.execute(stmt)]

    async def latest(
        self, scope_key: str, kind: EditionKind, period_keys: Sequence[str]
    ) -> dict[str, EditionBrief]:
        if not period_keys:
            return {}
        stmt = (
            select(*_BRIEF_COLUMNS)
            .ext(distinct_on(editions.c.period_key))
            .where(
                editions.c.scope == scope_key,
                editions.c.kind == kind.value,
                editions.c.period_key.in_(list(period_keys)),
            )
            .order_by(editions.c.period_key, *_NEWEST_FIRST)
        )
        async with self._engine.connect() as conn:
            return {row.period_key: _to_brief(row) for row in await conn.execute(stmt)}

    async def recent(self, limit: int) -> list[EditionBrief]:
        newest = (
            select(*_BRIEF_COLUMNS)
            .ext(distinct_on(editions.c.scope, editions.c.kind, editions.c.period_key))
            .where(editions.c.status == EditionStatus.PUBLISHED.value)
            .order_by(
                editions.c.scope,
                editions.c.kind,
                editions.c.period_key,
                editions.c.revision.desc(),
            )
            .subquery()
        )
        stmt = select(newest).order_by(newest.c.finished_at.desc()).limit(limit)
        async with self._engine.connect() as conn:
            return [_to_brief(row) for row in await conn.execute(stmt)]

    async def progress(self, edition_id: UUID) -> ProgressSnapshot | None:
        stmt = select(
            editions.c.status,
            editions.c.stage,
            editions.c.progress_seq,
            editions.c.progress,
            editions.c.error,
        ).where(editions.c.id == edition_id)
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt)).first()
        if row is None:
            return None
        return ProgressSnapshot(
            status=row.status,
            stage=row.stage,
            seq=row.progress_seq,
            progress=dict(row.progress or {}),
            error=row.error,
        )

    async def report(self, edition_id: UUID) -> ReportFile | None:
        stmt = (
            select(
                edition_reports.c.pdf,
                editions.c.scope_label,
                editions.c.kind,
                editions.c.period_key,
                editions.c.revision,
            )
            .join(editions, editions.c.id == edition_reports.c.edition_id)
            .where(edition_reports.c.edition_id == edition_id)
        )
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt)).first()
        if row is None:
            return None
        return ReportFile(
            pdf=bytes(row.pdf),
            scope_label=row.scope_label,
            kind=EditionKind(row.kind),
            period_key=row.period_key,
            revision=row.revision,
        )

    async def cover(self, edition_id: UUID) -> bytes | None:
        stmt = select(edition_reports.c.cover).where(edition_reports.c.edition_id == edition_id)
        async with self._engine.connect() as conn:
            cover = (await conn.execute(stmt)).scalar_one_or_none()
        return None if cover is None else bytes(cover)


def _of(scope_key: str, kind: EditionKind, period_key: str) -> tuple[Any, Any, Any]:
    return (
        editions.c.scope == scope_key,
        editions.c.kind == kind.value,
        editions.c.period_key == period_key,
    )


# ---------------------------------------------------------------- 行与领域对象的转换


def _to_brief(row: Row[*tuple[Any, ...]]) -> EditionBrief:
    return EditionBrief(
        id=row.id,
        scope_key=row.scope,
        scope_label=row.scope_label,
        kind=EditionKind(row.kind),
        period_key=row.period_key,
        revision=row.revision,
        status=row.status,
        final=row.final,
        headline=row.headline,
        lead=row.lead,
        writer=row.writer,
        model=row.model,
        report=None if row.report is None else ReportInfo(**row.report),
        requested_at=row.requested_at,
        finished_at=row.finished_at,
    )


def _to_row(edition: Edition) -> dict[str, Any]:
    period = edition.period
    return {
        "id": edition.id,
        "scope": edition.scope.key,
        "scope_label": edition.scope_label,
        "kind": period.kind.value,
        "period_key": period.key,
        "period_start": period.start,
        "period_end": period.end,
        "revision": edition.revision,
        "status": edition.status.value,
        "requested_at": edition.requested_at,
        "attempts": edition.attempts,
        "lease_until": edition.lease_until,
        "started_at": edition.started_at,
        "finished_at": edition.finished_at,
        "cutoff": edition.cutoff,
        "final": edition.final,
        "content": None if edition.draft is None else _draft_to_json(edition.draft),
        "materials": [_material_to_json(material) for material in edition.materials] or None,
        "stats": None if edition.stats is None else _stats_to_json(edition.stats),
        "report": None if edition.report is None else _report_to_json(edition.report),
        "writer": None if edition.writer is None else edition.writer.value,
        "model": edition.model,
        "prompt_version": edition.prompt_version,
        "usage": None if edition.usage is None else _usage_to_json(edition.usage),
        "notes": list(edition.notes),
        "error": edition.error,
    }


def _to_edition(row: Row[Any]) -> Edition:
    kind = EditionKind(row.kind)
    return Edition(
        id=row.id,
        scope=Scope.parse(row.scope),
        scope_label=row.scope_label,
        period=_period(kind, row.period_key, row.period_start, row.period_end),
        revision=row.revision,
        requested_at=row.requested_at,
        status=EditionStatus(row.status),
        attempts=row.attempts,
        lease_until=row.lease_until,
        started_at=row.started_at,
        finished_at=row.finished_at,
        cutoff=row.cutoff,
        final=row.final,
        draft=None if row.content is None else _draft_from_json(row.content),
        materials=tuple(_material_from_json(item) for item in row.materials or ()),
        stats=None if row.stats is None else _stats_from_json(row.stats),
        report=None if row.report is None else ReportInfo(**row.report),
        writer=None if row.writer is None else Writer(row.writer),
        model=row.model,
        prompt_version=row.prompt_version,
        usage=None if row.usage is None else Usage(**row.usage),
        notes=tuple(row.notes or ()),
        error=row.error,
    )


def _period(kind: EditionKind, key: str, start: datetime, end: datetime) -> Period:
    """从键还原当地日期。窗口的起止用库里存的，不依赖当前配置的时区。"""
    if kind is EditionKind.DAILY:
        first = last = date.fromisoformat(key)
    else:
        year, week = key.split("-W")
        first = date.fromisocalendar(int(year), int(week), 1)
        last = first + timedelta(days=6)
    return Period(kind=kind, key=key, first_day=first, last_day=last, start=start, end=end)


def _draft_to_json(draft: Draft) -> dict[str, Any]:
    return {
        "headline": draft.headline,
        "lead": draft.lead,
        "highlights": list(draft.highlights),
        "sections": [
            {
                "title": section.title,
                "kicker": section.kicker,
                "paragraphs": list(section.paragraphs),
            }
            for section in draft.sections
        ],
        "watch": list(draft.watch),
    }


def _draft_from_json(data: Mapping[str, Any]) -> Draft:
    return Draft(
        headline=data["headline"],
        lead=data["lead"],
        highlights=tuple(data["highlights"]),
        sections=tuple(
            Section(
                title=section["title"],
                kicker=section["kicker"],
                paragraphs=tuple(section["paragraphs"]),
            )
            for section in data["sections"]
        ),
        watch=tuple(data["watch"]),
    )


def _material_to_json(material: Material) -> dict[str, Any]:
    story = material.story
    return {
        "ref": material.ref,
        "readme": material.readme,
        "id": str(story.id),
        "heat": story.heat,
        "score": story.score,
        "sources": story.sources,
        "hours": story.hours,
        "first_seen_at": story.first_seen_at.isoformat(),
        "last_seen_at": story.last_seen_at.isoformat(),
        "daily_peaks": [[at.isoformat(), peak] for at, peak in story.daily_peaks],
        "appearances": [
            {
                "source_slug": item.source_slug,
                "source_name": item.source_name,
                "feed_slug": item.feed_slug,
                "feed_name": item.feed_name,
                "feed_kind": item.feed_kind,
                "category": item.category,
                "item_id": str(item.item_id),
                "title": item.title,
                "url": item.url,
                "excerpt": item.excerpt,
                "best_rank": item.best_rank,
                "hours": item.hours,
                "label": item.label,
                "heat": item.heat,
                "heat_label": item.heat_label,
                "language": item.language,
                "published_at": None
                if item.published_at is None
                else item.published_at.isoformat(),
            }
            for item in story.appearances
        ],
    }


def _material_from_json(data: Mapping[str, Any]) -> Material:
    return Material(
        ref=data["ref"],
        readme=data.get("readme"),
        story=Candidate(
            id=UUID(data["id"]),
            heat=data["heat"],
            score=data["score"],
            sources=data["sources"],
            hours=data["hours"],
            first_seen_at=datetime.fromisoformat(data["first_seen_at"]),
            last_seen_at=datetime.fromisoformat(data["last_seen_at"]),
            daily_peaks=tuple(
                (datetime.fromisoformat(at), peak) for at, peak in data.get("daily_peaks", ())
            ),
            appearances=tuple(
                Appearance(
                    source_slug=item["source_slug"],
                    source_name=item["source_name"],
                    feed_slug=item["feed_slug"],
                    feed_name=item["feed_name"],
                    feed_kind=item["feed_kind"],
                    category=item["category"],
                    item_id=UUID(item["item_id"]),
                    title=item["title"],
                    url=item["url"],
                    excerpt=item["excerpt"],
                    best_rank=item["best_rank"],
                    hours=item["hours"],
                    label=item["label"],
                    heat=item["heat"],
                    heat_label=item["heat_label"],
                    language=item.get("language"),
                    published_at=(
                        None
                        if item["published_at"] is None
                        else datetime.fromisoformat(item["published_at"])
                    ),
                )
                for item in data["appearances"]
            ),
        ),
    )


def _stats_to_json(stats: WindowStats) -> dict[str, Any]:
    return {
        "feeds": stats.feeds,
        "sources": stats.sources,
        "snapshots": stats.snapshots,
        "entries": stats.entries,
        "stories": stats.stories,
        "multi_source": stats.multi_source,
        "selected": stats.selected,
        "by_source": [
            {
                "source_slug": tally.source_slug,
                "source_name": tally.source_name,
                "category": tally.category,
                "stories": tally.stories,
                "selected": tally.selected,
            }
            for tally in stats.by_source
        ],
        "rhythm": [[at.isoformat(), count] for at, count in stats.rhythm],
        "bucket_seconds": stats.bucket_seconds,
        "carried": stats.carried,
    }


def _stats_from_json(data: Mapping[str, Any]) -> WindowStats:
    return WindowStats(
        feeds=data["feeds"],
        sources=data["sources"],
        snapshots=data["snapshots"],
        entries=data["entries"],
        stories=data["stories"],
        multi_source=data["multi_source"],
        selected=data["selected"],
        by_source=tuple(SourceTally(**tally) for tally in data["by_source"]),
        rhythm=tuple((datetime.fromisoformat(at), count) for at, count in data["rhythm"]),
        bucket_seconds=data["bucket_seconds"],
        carried=data.get("carried", 0),
    )


def _report_to_json(report: ReportInfo) -> dict[str, Any]:
    return {"pages": report.pages, "size": report.size, "layout": report.layout}


def _usage_to_json(usage: Usage) -> dict[str, int]:
    return {
        "calls": usage.calls,
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "duration_ms": usage.duration_ms,
    }
