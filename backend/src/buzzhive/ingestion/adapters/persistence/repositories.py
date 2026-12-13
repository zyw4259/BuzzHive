"""采集上下文的仓储、工作单元与只读查询（SQLAlchemy Core 实现）。

采用数据映射器风格：领域对象不认识数据库，行与对象之间的转换都在这里。
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, case, func, insert, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from buzzhive.ingestion.adapters.persistence.tables import feeds, fetch_runs, sources
from buzzhive.ingestion.application.ports import (
    CatalogSyncResult,
    ClaimedFeed,
    FeedStatus,
    FetchRunView,
)
from buzzhive.ingestion.domain.breaker import BreakerState, CircuitBreaker
from buzzhive.ingestion.domain.feed import Feed, FetchRun, SourceDef
from buzzhive.platform.uow import SqlUnitOfWork
from buzzhive.shared.ids import new_id
from buzzhive.shared.types import FeedKind, ItemType

_FEED_SELECT = select(feeds, sources.c.slug.label("source_slug")).join(
    sources, sources.c.id == feeds.c.source_id
)
# 新 Feed 首次抓取的时间彼此错开，避免进程一启动就同时打出所有请求。
_FIRST_RUN_STAGGER = timedelta(seconds=2)


class SqlFeedRepository:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def get(self, feed_id: UUID, *, for_update: bool = False) -> Feed | None:
        stmt = _FEED_SELECT.where(feeds.c.id == feed_id)
        if for_update:
            stmt = stmt.with_for_update(of=feeds)
        row = (await self._conn.execute(stmt)).first()
        return None if row is None else _to_feed(row)

    async def get_by_slug(self, slug: str) -> Feed | None:
        row = (await self._conn.execute(_FEED_SELECT.where(feeds.c.slug == slug))).first()
        return None if row is None else _to_feed(row)

    async def claim_due(self, now: datetime, *, limit: int, lease: timedelta) -> list[ClaimedFeed]:
        # FOR UPDATE SKIP LOCKED：并发的调度器各取各的，不会互相等待，也不会取到同一行。
        due = (
            select(feeds.c.id)
            .where(feeds.c.enabled, feeds.c.in_catalog, feeds.c.next_run_at <= now)
            .order_by(feeds.c.next_run_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        claimed_ids = (
            (
                await self._conn.execute(
                    update(feeds)
                    .where(feeds.c.id.in_(due))
                    .values(next_run_at=now + lease)
                    .returning(feeds.c.id)
                )
            )
            .scalars()
            .all()
        )
        if not claimed_ids:
            return []
        rows = await self._conn.execute(
            select(feeds.c.id, feeds.c.slug, sources.c.slug.label("source_slug"))
            .join(sources, sources.c.id == feeds.c.source_id)
            .where(feeds.c.id.in_(claimed_ids))
            .order_by(feeds.c.slug)
        )
        return [ClaimedFeed(id=r.id, slug=r.slug, source_slug=r.source_slug) for r in rows]

    async def save(self, feed: Feed) -> None:
        cooldown = feed.breaker.cooldown
        await self._conn.execute(
            update(feeds)
            .where(feeds.c.id == feed.id)
            .values(
                current_interval_sec=int(feed.current_interval.total_seconds()),
                next_run_at=feed.next_run_at,
                enabled=feed.enabled,
                breaker_state=feed.breaker.state.value,
                consecutive_failures=feed.breaker.consecutive_failures,
                breaker_cooldown_sec=None if cooldown is None else int(cooldown.total_seconds()),
                breaker_retry_at=feed.breaker.retry_at,
                unchanged_streak=feed.unchanged_streak,
                last_content_hash=feed.last_content_hash,
                last_attempt_at=feed.last_attempt_at,
                last_success_at=feed.last_success_at,
                last_error=feed.last_error,
                updated_at=func.now(),
            )
        )

    async def sync_catalog(
        self, source_defs: Sequence[SourceDef], now: datetime
    ) -> CatalogSyncResult:
        created = updated = 0
        slugs: list[str] = []
        position = 0
        for source_def in source_defs:
            source_stmt = pg_insert(sources).values(
                id=new_id(),
                slug=source_def.slug,
                name=source_def.name,
                category=source_def.category,
                homepage=source_def.homepage,
            )
            source_id = (
                await self._conn.execute(
                    source_stmt.on_conflict_do_update(
                        index_elements=[sources.c.slug],
                        set_={
                            "name": source_stmt.excluded.name,
                            "category": source_stmt.excluded.category,
                            "homepage": source_stmt.excluded.homepage,
                        },
                    ).returning(sources.c.id)
                )
            ).scalar_one()

            for feed_def in source_def.feeds:
                interval_sec = int(feed_def.interval.total_seconds())
                feed_stmt = pg_insert(feeds).values(
                    id=new_id(),
                    source_id=source_id,
                    slug=feed_def.slug,
                    name=feed_def.name,
                    kind=feed_def.kind.value,
                    item_type=feed_def.item_type.value,
                    adapter=feed_def.adapter,
                    config=dict(feed_def.config),
                    min_entries=feed_def.min_entries,
                    heat_label=feed_def.heat_label,
                    base_interval_sec=interval_sec,
                    current_interval_sec=interval_sec,
                    next_run_at=now + _FIRST_RUN_STAGGER * position,
                    in_catalog=True,
                )
                excluded = feed_stmt.excluded
                # 已存在的 Feed 只更新静态定义，运行状态与人工开关保持不变。
                inserted = (
                    await self._conn.execute(
                        feed_stmt.on_conflict_do_update(
                            index_elements=[feeds.c.slug],
                            set_={
                                "source_id": excluded.source_id,
                                "name": excluded.name,
                                "kind": excluded.kind,
                                "item_type": excluded.item_type,
                                "adapter": excluded.adapter,
                                "config": excluded.config,
                                "min_entries": excluded.min_entries,
                                "heat_label": excluded.heat_label,
                                "base_interval_sec": excluded.base_interval_sec,
                                # 基准周期改了才重置当前周期，否则保留自适应调度的结果
                                "current_interval_sec": case(
                                    (
                                        feeds.c.base_interval_sec != excluded.base_interval_sec,
                                        excluded.base_interval_sec,
                                    ),
                                    else_=feeds.c.current_interval_sec,
                                ),
                                "in_catalog": True,
                                "updated_at": func.now(),
                            },
                        ).returning(literal_column("(xmax = 0)").label("inserted"))
                    )
                ).scalar_one()
                created += int(inserted)
                updated += int(not inserted)
                slugs.append(feed_def.slug)
                position += 1

        retired = (
            await self._conn.execute(
                update(feeds)
                .where(feeds.c.in_catalog, feeds.c.slug.not_in(slugs))
                .values(in_catalog=False, updated_at=func.now())
                .returning(feeds.c.id)
            )
        ).all()
        return CatalogSyncResult(
            sources=len(source_defs),
            feeds_created=created,
            feeds_updated=updated,
            feeds_retired=len(retired),
        )


class SqlFetchRunRepository:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def add(self, run: FetchRun) -> None:
        await self._conn.execute(
            insert(fetch_runs).values(
                id=run.id,
                feed_id=run.feed_id,
                started_at=run.started_at,
                finished_at=run.finished_at,
                outcome=run.outcome.value,
                entry_count=run.entry_count,
                duration_ms=run.duration_ms,
                content_hash=run.content_hash,
                error=run.error,
            )
        )


class SqlIngestionUnitOfWork(SqlUnitOfWork):
    _feeds: SqlFeedRepository
    _runs: SqlFetchRunRepository

    def _bind(self, conn: AsyncConnection) -> None:
        self._feeds = SqlFeedRepository(conn)
        self._runs = SqlFetchRunRepository(conn)

    @property
    def feeds(self) -> SqlFeedRepository:
        return self._feeds

    @property
    def runs(self) -> SqlFetchRunRepository:
        return self._runs


class SqlFeedStatusQuery:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def list_status(self) -> list[FeedStatus]:
        stmt = (
            select(
                feeds.c.slug,
                feeds.c.name,
                sources.c.slug.label("source_slug"),
                sources.c.name.label("source_name"),
                sources.c.category,
                feeds.c.config["section"].astext.label("section"),
                feeds.c.kind,
                feeds.c.enabled,
                feeds.c.current_interval_sec,
                feeds.c.breaker_state,
                feeds.c.consecutive_failures,
                feeds.c.next_run_at,
                feeds.c.last_attempt_at,
                feeds.c.last_success_at,
                feeds.c.last_error,
            )
            .join(sources, sources.c.id == feeds.c.source_id)
            .where(feeds.c.in_catalog)
            # 主键是 UUIDv7，按主键排序就是目录文件里的先后顺序，与热榜页上的顺序一致
            .order_by(feeds.c.id)
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return [
            FeedStatus(
                slug=r.slug,
                name=r.name,
                source_slug=r.source_slug,
                source_name=r.source_name,
                category=r.category,
                section=r.section,
                kind=r.kind,
                enabled=r.enabled,
                interval_sec=r.current_interval_sec,
                breaker_state=r.breaker_state,
                consecutive_failures=r.consecutive_failures,
                next_run_at=r.next_run_at,
                last_attempt_at=r.last_attempt_at,
                last_success_at=r.last_success_at,
                last_error=r.last_error,
            )
            for r in rows
        ]

    async def recent_runs(self, feed_slug: str, limit: int) -> list[FetchRunView]:
        stmt = (
            select(
                fetch_runs.c.started_at,
                fetch_runs.c.outcome,
                fetch_runs.c.entry_count,
                fetch_runs.c.duration_ms,
                fetch_runs.c.error,
            )
            .join(feeds, feeds.c.id == fetch_runs.c.feed_id)
            .where(feeds.c.slug == feed_slug)
            .order_by(fetch_runs.c.started_at.desc())
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return [
            FetchRunView(
                started_at=r.started_at,
                outcome=r.outcome,
                entry_count=r.entry_count,
                duration_ms=r.duration_ms,
                error=r.error,
            )
            for r in rows
        ]


def _to_feed(row: Row[Any]) -> Feed:
    cooldown = row.breaker_cooldown_sec
    return Feed(
        id=row.id,
        source_id=row.source_id,
        source_slug=row.source_slug,
        slug=row.slug,
        name=row.name,
        kind=FeedKind(row.kind),
        item_type=ItemType(row.item_type),
        adapter=row.adapter,
        config=row.config,
        base_interval=timedelta(seconds=row.base_interval_sec),
        current_interval=timedelta(seconds=row.current_interval_sec),
        min_entries=row.min_entries,
        enabled=row.enabled,
        next_run_at=row.next_run_at,
        breaker=CircuitBreaker(
            state=BreakerState(row.breaker_state),
            consecutive_failures=row.consecutive_failures,
            cooldown=None if cooldown is None else timedelta(seconds=cooldown),
            retry_at=row.breaker_retry_at,
        ),
        unchanged_streak=row.unchanged_streak,
        last_content_hash=row.last_content_hash,
        last_attempt_at=row.last_attempt_at,
        last_success_at=row.last_success_at,
        last_error=row.last_error,
    )
