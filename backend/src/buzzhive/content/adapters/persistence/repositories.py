"""内容上下文的仓储、工作单元与只读查询（SQLAlchemy Core 实现）。"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, literal_column, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from buzzhive.content.adapters.persistence.tables import feed_entries, items, rank_snapshots
from buzzhive.content.application.ports import (
    BoardEntry,
    BoardRow,
    BoardView,
    FeedInfo,
    SearchHit,
    TimelineBucket,
    UpsertedItem,
)
from buzzhive.content.domain.normalize import ItemDraft
from buzzhive.platform.uow import SqlUnitOfWork
from buzzhive.shared.clock import Clock
from buzzhive.shared.ids import new_id
from buzzhive.shared.types import FeedKind, ItemType


class SqlItemRepository:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def upsert_many(
        self,
        source_id: UUID,
        item_type: ItemType,
        drafts: Sequence[ItemDraft],
        seen_at: datetime,
    ) -> list[UpsertedItem]:
        if not drafts:
            return []
        stmt = pg_insert(items).values(
            [
                {
                    "id": new_id(),
                    "source_id": source_id,
                    "external_id": draft.external_id,
                    "item_type": item_type.value,
                    "title": draft.title,
                    "url": draft.url,
                    "canonical_url": draft.canonical_url,
                    "excerpt": draft.excerpt,
                    "author": draft.author,
                    "published_at": draft.published_at,
                    "heat": draft.heat,
                    "extra": dict(draft.extra),
                    "first_seen_at": seen_at,
                    "last_seen_at": seen_at,
                }
                for draft in drafts
            ]
        )
        new = stmt.excluded
        # 冲突（条目已存在）时更新会变的字段。GREATEST/LEAST/COALESCE 让结果与事件到达顺序无关：
        # 即使旧事件晚到，也不会把时间往回改，或用空值盖掉已有内容。
        stmt = stmt.on_conflict_do_update(
            index_elements=[items.c.source_id, items.c.external_id],
            set_={
                "title": new.title,
                "url": new.url,
                "canonical_url": new.canonical_url,
                "excerpt": func.coalesce(new.excerpt, items.c.excerpt),
                "author": func.coalesce(new.author, items.c.author),
                "published_at": func.coalesce(items.c.published_at, new.published_at),
                "heat": func.coalesce(new.heat, items.c.heat),
                "extra": new.extra,
                "first_seen_at": func.least(items.c.first_seen_at, new.first_seen_at),
                "last_seen_at": func.greatest(items.c.last_seen_at, new.last_seen_at),
            },
        ).returning(
            items.c.id,
            items.c.external_id,
            # xmax 为 0 说明这一行是本次语句新插入的，而不是被更新的
            literal_column("(items.xmax = 0)").label("inserted"),
        )
        rows = (await self._conn.execute(stmt)).all()
        return [
            UpsertedItem(id=row.id, external_id=row.external_id, inserted=bool(row.inserted))
            for row in rows
        ]


class SqlBoardRepository:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def touch_entries(
        self, feed_id: UUID, rows: Sequence[BoardRow], seen_at: datetime
    ) -> None:
        if not rows:
            return
        stmt = pg_insert(feed_entries).values(
            [
                {
                    "feed_id": feed_id,
                    "item_id": row.item_id,
                    "first_seen_at": seen_at,
                    "last_seen_at": seen_at,
                    "best_rank": row.rank,
                    "last_rank": row.rank,
                }
                for row in rows
            ]
        )
        new = stmt.excluded
        await self._conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[feed_entries.c.feed_id, feed_entries.c.item_id],
                set_={
                    "first_seen_at": func.least(feed_entries.c.first_seen_at, new.first_seen_at),
                    "last_seen_at": func.greatest(feed_entries.c.last_seen_at, new.last_seen_at),
                    # LEAST 会忽略 NULL，所以流型 Feed（无位次）这里保持为空
                    "best_rank": func.least(feed_entries.c.best_rank, new.best_rank),
                    "last_rank": new.last_rank,
                },
                # 旧事件晚到时，不要用它的位次覆盖更新的位次
                where=new.last_seen_at >= feed_entries.c.last_seen_at,
            )
        )

    async def add_snapshot(
        self, feed_id: UUID, captured_at: datetime, rows: Sequence[BoardRow]
    ) -> None:
        ranked = [row for row in rows if row.rank is not None]
        if not ranked:
            return
        await self._conn.execute(
            pg_insert(rank_snapshots)
            .values(
                [
                    {
                        "feed_id": feed_id,
                        "captured_at": captured_at,
                        "rank": row.rank,
                        "item_id": row.item_id,
                        "heat_value": row.heat,
                    }
                    for row in ranked
                ]
            )
            .on_conflict_do_nothing()
        )


class SqlContentUnitOfWork(SqlUnitOfWork):
    _items: SqlItemRepository
    _boards: SqlBoardRepository

    def _bind(self, conn: AsyncConnection) -> None:
        self._items = SqlItemRepository(conn)
        self._boards = SqlBoardRepository(conn)

    @property
    def items(self) -> SqlItemRepository:
        return self._items

    @property
    def boards(self) -> SqlBoardRepository:
        return self._boards


# ---------------------------------------------------------------- 只读查询
#
# 读路径允许跨上下文读表（这里要连 feeds、sources），用手写 SQL 表达，
# 不导入采集上下文的任何 Python 模块。见设计文档 4.4 节「读路径的务实例外」。

_FEED_COLUMNS = """
    f.id, f.slug, f.name, f.kind, f.item_type, f.heat_label,
    s.slug AS source_slug, s.name AS source_name, s.homepage AS source_homepage, s.category
"""

_FEED_SQL = text(
    f"SELECT {_FEED_COLUMNS} FROM feeds f JOIN sources s ON s.id = f.source_id WHERE f.slug = :slug"
)

# 主键是 UUIDv7，按主键排序就是目录里的先后顺序。
_FEEDS_SQL = text(
    f"SELECT {_FEED_COLUMNS} FROM feeds f JOIN sources s ON s.id = f.source_id "
    "WHERE f.in_catalog ORDER BY f.id"
)

# 榜单型：取目标时刻之前最近的一份快照（cur），连上它的前一份（prev）得出位次变化，
# 并带出后一份（nxt）的时刻，界面据此逐份翻看。
_RANKING_SQL = text(
    """
    WITH cur AS (
        SELECT max(captured_at) AS at FROM rank_snapshots
        WHERE feed_id = :feed_id AND captured_at <= :at
    ), prev AS (
        SELECT max(sn.captured_at) AS at FROM rank_snapshots sn, cur
        WHERE sn.feed_id = :feed_id AND sn.captured_at < cur.at
    ), nxt AS (
        SELECT min(sn.captured_at) AS at FROM rank_snapshots sn, cur
        WHERE sn.feed_id = :feed_id AND sn.captured_at > cur.at
    )
    SELECT sn.captured_at, prev.at AS previous_captured_at, nxt.at AS next_captured_at,
           sn.rank, p.rank AS previous_rank, sn.heat_value AS heat,
           i.id AS item_id, i.title, i.url, i.excerpt, i.author, i.published_at, i.extra,
           fe.first_seen_at, fe.best_rank
    FROM cur
    JOIN rank_snapshots sn ON sn.feed_id = :feed_id AND sn.captured_at = cur.at
    JOIN items i ON i.id = sn.item_id
    JOIN feed_entries fe ON fe.feed_id = sn.feed_id AND fe.item_id = sn.item_id
    CROSS JOIN prev
    CROSS JOIN nxt
    LEFT JOIN rank_snapshots p
           ON p.feed_id = :feed_id AND p.captured_at = prev.at AND p.item_id = sn.item_id
    ORDER BY sn.rank
    LIMIT :limit
    """
)

# 流型：取目标时刻之前出现过的条目，按发布时间倒序。
_STREAM_SQL = text(
    """
    SELECT NULL::timestamptz AS captured_at, NULL::timestamptz AS previous_captured_at,
           NULL::timestamptz AS next_captured_at,
           NULL::int AS rank, NULL::int AS previous_rank, i.heat,
           i.id AS item_id, i.title, i.url, i.excerpt, i.author, i.published_at, i.extra,
           fe.first_seen_at, fe.best_rank
    FROM feed_entries fe
    JOIN items i ON i.id = fe.item_id
    WHERE fe.feed_id = :feed_id AND fe.first_seen_at <= :at
    ORDER BY coalesce(i.published_at, fe.first_seen_at) DESC, i.id DESC
    LIMIT :limit
    """
)

# 一个 Feed 的「变化」：榜单型是出现一份新快照，流型是出现新条目。
# UNION 会把同一个 Feed 在同一时刻的重复行合并掉。
# new_items 是这段时间里新上榜的条目数，比「变了几次」更能反映有多少新东西出现。
_TIMELINE_SQL = text(
    """
    WITH events AS (
        SELECT feed_id, captured_at AS at FROM rank_snapshots
        WHERE captured_at >= :since AND captured_at <= :until
          AND (CAST(:feed_id AS uuid) IS NULL OR feed_id = CAST(:feed_id AS uuid))
        UNION
        SELECT feed_id, first_seen_at AS at FROM feed_entries
        WHERE first_seen_at >= :since AND first_seen_at <= :until
          AND (CAST(:feed_id AS uuid) IS NULL OR feed_id = CAST(:feed_id AS uuid))
    ), changed AS (
        SELECT floor(extract(epoch FROM at) / :bucket) AS slot,
               count(DISTINCT feed_id) AS feeds, count(*) AS changes
        FROM events
        GROUP BY 1
    ), fresh AS (
        SELECT floor(extract(epoch FROM first_seen_at) / :bucket) AS slot, count(*) AS new_items
        FROM feed_entries
        WHERE first_seen_at >= :since AND first_seen_at <= :until
          AND (CAST(:feed_id AS uuid) IS NULL OR feed_id = CAST(:feed_id AS uuid))
        GROUP BY 1
    )
    SELECT to_timestamp(changed.slot * :bucket) AS bucket,
           changed.feeds, changed.changes, coalesce(fresh.new_items, 0) AS new_items
    FROM changed
    LEFT JOIN fresh USING (slot)
    ORDER BY 1
    """
)

# 一个条目可能同时在多个 Feed 上（如 GitHub 日榜与周榜），每个条目只取最近在榜的那一条记录。
_SEARCH_SQL = text(
    r"""
    SELECT * FROM (
        SELECT DISTINCT ON (i.id)
               i.id AS item_id, i.title, i.url, i.excerpt,
               f.slug AS feed_slug, f.name AS feed_name, s.name AS source_name, s.category,
               fe.first_seen_at, fe.last_seen_at, fe.best_rank
        FROM items i
        JOIN feed_entries fe ON fe.item_id = i.id
        JOIN feeds f ON f.id = fe.feed_id
        JOIN sources s ON s.id = f.source_id
        WHERE i.title ILIKE :pattern ESCAPE '\' OR i.excerpt ILIKE :pattern ESCAPE '\'
        ORDER BY i.id, fe.last_seen_at DESC
    ) hits
    ORDER BY last_seen_at DESC, item_id
    LIMIT :limit
    """
)


def like_pattern(query: str) -> str:
    """把用户输入变成 LIKE 模式：通配符按字面匹配，两端加 %。"""
    escaped = query.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    return f"%{escaped}%"


class SqlBoardQuery:
    def __init__(self, engine: AsyncEngine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    async def board(
        self, feed_slug: str, *, at: datetime | None = None, limit: int = 50
    ) -> BoardView | None:
        async with self._engine.connect() as conn:
            feed_row = (await conn.execute(_FEED_SQL, {"slug": feed_slug})).first()
            if feed_row is None:
                return None
            return await self._load(conn, _to_feed_info(feed_row), at, limit)

    async def wall(self, *, at: datetime | None = None, limit: int = 10) -> list[BoardView]:
        async with self._engine.connect() as conn:
            feed_rows = (await conn.execute(_FEEDS_SQL)).all()
            return [await self._load(conn, _to_feed_info(row), at, limit) for row in feed_rows]

    async def timeline(
        self, *, since: datetime, bucket: timedelta, feed_slug: str | None = None
    ) -> list[TimelineBucket] | None:
        async with self._engine.connect() as conn:
            feed_id: UUID | None = None
            if feed_slug is not None:
                feed_row = (await conn.execute(_FEED_SQL, {"slug": feed_slug})).first()
                if feed_row is None:
                    return None
                feed_id = feed_row.id
            rows = await conn.execute(
                _TIMELINE_SQL,
                {
                    "since": since,
                    "until": self._clock.now(),
                    "bucket": int(bucket.total_seconds()),
                    "feed_id": feed_id,
                },
            )
            return [
                TimelineBucket(
                    at=row.bucket, feeds=row.feeds, changes=row.changes, new_items=row.new_items
                )
                for row in rows
            ]

    async def search(self, query: str, *, limit: int = 30) -> list[SearchHit]:
        async with self._engine.connect() as conn:
            rows = await conn.execute(_SEARCH_SQL, {"pattern": like_pattern(query), "limit": limit})
            return [
                SearchHit(
                    item_id=row.item_id,
                    title=row.title,
                    url=row.url,
                    excerpt=row.excerpt,
                    feed_slug=row.feed_slug,
                    feed_name=row.feed_name,
                    source_name=row.source_name,
                    category=row.category,
                    first_seen_at=row.first_seen_at,
                    last_seen_at=row.last_seen_at,
                    best_rank=row.best_rank,
                )
                for row in rows
            ]

    async def _load(
        self, conn: AsyncConnection, feed: FeedInfo, at: datetime | None, limit: int
    ) -> BoardView:
        sql = _RANKING_SQL if feed.kind == FeedKind.RANKING else _STREAM_SQL
        params: dict[str, Any] = {
            "feed_id": feed.id,
            "limit": limit,
            "at": at if at is not None else self._clock.now(),
        }
        rows = (await conn.execute(sql, params)).all()
        return BoardView(
            feed=feed,
            captured_at=rows[0].captured_at if rows else None,
            previous_captured_at=rows[0].previous_captured_at if rows else None,
            next_captured_at=rows[0].next_captured_at if rows else None,
            entries=[
                BoardEntry(
                    item_id=row.item_id,
                    rank=row.rank,
                    previous_rank=row.previous_rank,
                    title=row.title,
                    url=row.url,
                    heat=row.heat,
                    excerpt=row.excerpt,
                    author=row.author,
                    published_at=row.published_at,
                    first_seen_at=row.first_seen_at,
                    best_rank=row.best_rank,
                    extra=dict(row.extra or {}),
                )
                for row in rows
            ],
        )


def _to_feed_info(row: Row[Any]) -> FeedInfo:
    return FeedInfo(
        id=row.id,
        slug=row.slug,
        name=row.name,
        kind=row.kind,
        item_type=row.item_type,
        source_slug=row.source_slug,
        source_name=row.source_name,
        source_homepage=row.source_homepage,
        category=row.category,
        heat_label=row.heat_label,
    )
