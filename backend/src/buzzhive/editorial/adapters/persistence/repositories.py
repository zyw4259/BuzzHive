"""刊期的写入、进度和只读查询。正文和文件内容分别读取。"""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, or_, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from buzzhive.editorial.adapters.persistence.mapping import to_brief, to_edition, to_row
from buzzhive.editorial.adapters.persistence.tables import edition_reports, editions
from buzzhive.editorial.application.ports import EditionBrief, ProgressSnapshot, ReportFile
from buzzhive.editorial.domain.edition import (
    Edition,
    EditionStatus,
    Report,
)
from buzzhive.editorial.domain.period import EditionKind
from buzzhive.platform.uow import SqlUnitOfWork
from buzzhive.shared.clock import Clock

_ACTIVE = (EditionStatus.QUEUED.value, EditionStatus.RUNNING.value)


class SqlEditionRepository:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def lock_requests(self) -> None:
        # 所有范围共享 24 小时额度。只串行化查重、计数和入队，不锁取材和生成。
        await self._conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('buzzhive.edition.request', 0))")
        )

    async def add(self, edition: Edition) -> None:
        await self._conn.execute(insert(editions).values(to_row(edition)))

    async def save(self, edition: Edition) -> None:
        row = to_row(edition)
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
        return None if row is None else to_edition(row)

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
        return None if row is None else to_edition(row)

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
        return None if row is None else to_edition(row)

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
            return None if row is None else to_edition(row)

    async def find(
        self, scope_key: str, kind: EditionKind, period_key: str, revision: int | None = None
    ) -> Edition | None:
        stmt = select(editions).where(*_of(scope_key, kind, period_key))
        if revision is not None:
            stmt = stmt.where(editions.c.revision == revision)
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt.order_by(*_NEWEST_FIRST).limit(1))).first()
            return None if row is None else to_edition(row)

    async def revisions(
        self, scope_key: str, kind: EditionKind, period_key: str
    ) -> list[EditionBrief]:
        stmt = (
            select(*_BRIEF_COLUMNS)
            .where(*_of(scope_key, kind, period_key))
            .order_by(editions.c.revision.desc())
        )
        async with self._engine.connect() as conn:
            return [to_brief(row) for row in await conn.execute(stmt)]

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
            return {row.period_key: to_brief(row) for row in await conn.execute(stmt)}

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
            return [to_brief(row) for row in await conn.execute(stmt)]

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
