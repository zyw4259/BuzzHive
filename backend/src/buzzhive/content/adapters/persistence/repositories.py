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
    WindowEntry,
    WindowScan,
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

# 总览与主榜不计入板块分榜：板块第一不代表全站第一。
_FEEDS_SQL = text(
    f"SELECT {_FEED_COLUMNS} FROM feeds f JOIN sources s ON s.id = f.source_id "
    "WHERE f.in_catalog AND f.config->>'section' IS NULL ORDER BY f.id"
)

# 榜单型：取目标时刻之前最近的一份快照（cur），连上它的前一份（prev）得出位次变化，
# 并带出后一份（nxt）的时刻。合法空榜没有位次行，以变为空榜的那次抓取为快照，
# 否则安静的板块会一直显示过期的热帖。失败和内容未变化的抓取都不产生快照。
_RANKING_SQL = text(
    """
    WITH snapshots AS NOT MATERIALIZED (
        SELECT captured_at AS at FROM rank_snapshots WHERE feed_id = :feed_id
        UNION ALL
        SELECT finished_at AS at FROM fetch_runs
        WHERE feed_id = :feed_id AND outcome = 'changed' AND entry_count = 0
    ), cur AS (
        SELECT at FROM snapshots WHERE at <= :at ORDER BY at DESC LIMIT 1
    ), adjacent AS (
        SELECT cur.at,
               (SELECT at FROM snapshots WHERE at < cur.at ORDER BY at DESC LIMIT 1) AS prev,
               (SELECT at FROM snapshots WHERE at > cur.at ORDER BY at LIMIT 1) AS nxt
        FROM cur
    )
    SELECT a.at AS captured_at, a.prev AS previous_captured_at, a.nxt AS next_captured_at,
           sn.rank, p.rank AS previous_rank, sn.heat_value AS heat,
           i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt, i.author,
           i.published_at, i.extra,
           fe.first_seen_at, fe.best_rank
    FROM adjacent a
    LEFT JOIN rank_snapshots sn ON sn.feed_id = :feed_id AND sn.captured_at = a.at
    LEFT JOIN items i ON i.id = sn.item_id
    LEFT JOIN feed_entries fe ON fe.feed_id = sn.feed_id AND fe.item_id = sn.item_id
    LEFT JOIN rank_snapshots p
           ON p.feed_id = :feed_id AND p.captured_at = a.prev AND p.item_id = sn.item_id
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
           i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt, i.author,
           i.published_at, i.extra,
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
    WITH selected AS (
        SELECT id FROM feeds
        WHERE id = CAST(:feed_id AS uuid)
           OR (CAST(:feed_id AS uuid) IS NULL AND config->>'section' IS NULL)
    ), events AS (
        SELECT feed_id, captured_at AS at FROM rank_snapshots JOIN selected ON id = feed_id
        WHERE captured_at >= :since AND captured_at <= :until
        UNION
        SELECT feed_id, finished_at AS at FROM fetch_runs JOIN selected ON selected.id = feed_id
        WHERE finished_at >= :since AND finished_at <= :until
          AND outcome = 'changed' AND entry_count = 0
        UNION
        SELECT feed_id, first_seen_at AS at FROM feed_entries JOIN selected ON id = feed_id
        WHERE first_seen_at >= :since AND first_seen_at <= :until
    ), changed AS (
        SELECT floor(extract(epoch FROM at) / :bucket) AS slot,
               count(DISTINCT feed_id) AS feeds, count(*) AS changes
        FROM events
        GROUP BY 1
    ), fresh AS (
        SELECT floor(extract(epoch FROM first_seen_at) / :bucket) AS slot, count(*) AS new_items
        FROM feed_entries JOIN selected ON id = feed_id
        WHERE first_seen_at >= :since AND first_seen_at <= :until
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
                    canonical_url=row.canonical_url,
                    heat=row.heat,
                    excerpt=row.excerpt,
                    author=row.author,
                    published_at=row.published_at,
                    first_seen_at=row.first_seen_at,
                    best_rank=row.best_rank,
                    extra=dict(row.extra or {}),
                )
                for row in rows
                if row.item_id is not None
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


# ---------------------------------------------------------------- 一段时间窗口内的条目
#
# 日报、周报的取材。范围用 category / source 两个可空的参数限定，都为空即全部。

_SCOPE_CTE = """
    scope AS (
        SELECT f.id, f.kind
        FROM feeds f JOIN sources s ON s.id = f.source_id
        WHERE f.in_catalog AND f.config->>'section' IS NULL
          AND (CAST(:category AS text) IS NULL OR s.category = :category)
          AND (CAST(:source AS text) IS NULL OR s.slug = :source)
    )
"""

_SCOPE_FEEDS_SQL = text(
    f"SELECT {_FEED_COLUMNS} FROM feeds f JOIN sources s ON s.id = f.source_id "
    "WHERE f.in_catalog AND f.config->>'section' IS NULL "
    "AND (CAST(:category AS text) IS NULL OR s.category = :category) "
    "AND (CAST(:source AS text) IS NULL OR s.slug = :source) ORDER BY f.id"
)

# 榜单型：一个条目在窗口里的表现，全部从快照里读，不看在榜记录的起止。
# 在榜记录只有「最早」「最晚」两个时刻：上过榜、掉下去、过几天又上来的条目，
# 中间那几天其实不在榜，光看起止会把它算进去。
#
#   - 快照只在榜单变了的时候才写，所以一份快照「管」到下一份快照为止（times.to_at）。
#     窗口开始那一刻的榜单是开始之前最近的一份（opening），它从窗口的起点管起。
#   - 位次取条目出现过的各份快照里最高的；在榜时长是这些快照所管时段的总和。
#   - 窗口里最后一份快照管到窗口结束；采集中途停了的话，以条目最后一次被看到的时刻为限
#     （在榜记录的 last_seen_at 每次抓取都更新，即使榜单没变）。
#   - 窗口开始之后再也没被看到过的条目不算：没有证据说明它在这段时间里在榜。
#
# 流型没有「在榜」的概念，一条快讯只算进第一次见到它的那个窗口。
_WINDOW_SQL = text(
    f"""
    WITH {_SCOPE_CTE}, opening AS (
        SELECT sc.id AS feed_id,
               (SELECT max(captured_at) FROM rank_snapshots
                WHERE feed_id = sc.id AND captured_at < :start) AS at
        FROM scope sc
    ), stamps AS (
        SELECT feed_id, at FROM opening WHERE at IS NOT NULL
        UNION ALL
        SELECT DISTINCT rs.feed_id, rs.captured_at
        FROM scope sc
        JOIN rank_snapshots rs
          ON rs.feed_id = sc.id AND rs.captured_at >= :start AND rs.captured_at < :end
    ), times AS (
        SELECT feed_id, at,
               greatest(at, :start) AS from_at,
               coalesce(lead(at) OVER (PARTITION BY feed_id ORDER BY at), :end) AS to_at
        FROM stamps
    ), ranks AS (
        SELECT rs.feed_id, rs.item_id,
               min(rs.rank) AS best_rank,
               max(rs.heat_value) AS peak_heat,
               min(t.from_at) AS first_at,
               max(t.to_at) AS last_at,
               sum(extract(epoch FROM t.to_at - t.from_at)) AS present_seconds
        FROM times t
        JOIN rank_snapshots rs ON rs.feed_id = t.feed_id AND rs.captured_at = t.at
        GROUP BY rs.feed_id, rs.item_id
    )
    SELECT fe.feed_id, i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt,
           i.published_at, i.extra,
           r.first_at AS seen_from,
           least(r.last_at, fe.last_seen_at) AS seen_to,
           r.present_seconds,
           r.best_rank,
           coalesce(r.peak_heat, i.heat) AS peak_heat
    FROM ranks r
    JOIN feed_entries fe ON fe.feed_id = r.feed_id AND fe.item_id = r.item_id
    JOIN items i ON i.id = fe.item_id
    WHERE fe.last_seen_at >= :start
    UNION ALL
    SELECT fe.feed_id, i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt,
           i.published_at, i.extra,
           fe.first_seen_at AS seen_from,
           least(fe.last_seen_at, :end) AS seen_to,
           NULL AS present_seconds,
           NULL AS best_rank,
           i.heat AS peak_heat
    FROM feed_entries fe
    JOIN scope sc ON sc.id = fe.feed_id AND sc.kind <> 'ranking'
    JOIN items i ON i.id = fe.item_id
    WHERE fe.first_seen_at >= :start AND fe.first_seen_at < :end
    ORDER BY feed_id, item_id
    """
)

_WINDOW_SNAPSHOTS_SQL = text(
    f"""
    WITH {_SCOPE_CTE}
    SELECT count(*) FROM (
        SELECT DISTINCT rs.feed_id, rs.captured_at
        FROM scope sc
        JOIN rank_snapshots rs
          ON rs.feed_id = sc.id AND rs.captured_at >= :start AND rs.captured_at < :end
    ) snapshots
    """
)

# 报架上每一格的条目数，一次查出许多个窗口，所以只看在榜记录，不去翻快照：
# 榜单型按「最早、最晚在榜」与窗口有没有交集来数，是个上限（离榜又回来的条目，中间的窗口也算了）；
# 流型与取材的口径一致，只算第一次见到它的那个窗口。
_COVERAGE_SQL = text(
    f"""
    WITH {_SCOPE_CTE}
    SELECT w.idx, count(fe.item_id) AS entries
    FROM unnest(CAST(:starts AS timestamptz[]), CAST(:ends AS timestamptz[]))
         WITH ORDINALITY AS w(starts_at, ends_at, idx)
    LEFT JOIN (feed_entries fe JOIN scope sc ON sc.id = fe.feed_id)
           ON fe.first_seen_at < w.ends_at
          AND CASE WHEN sc.kind = 'ranking' THEN fe.last_seen_at >= w.starts_at
                   ELSE fe.first_seen_at >= w.starts_at END
    GROUP BY w.idx
    ORDER BY w.idx
    """
)


class SqlWindowQuery:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def feeds(
        self, *, category: str | None = None, source: str | None = None
    ) -> list[FeedInfo]:
        async with self._engine.connect() as conn:
            rows = await conn.execute(_SCOPE_FEEDS_SQL, {"category": category, "source": source})
            return [_to_feed_info(row) for row in rows]

    async def scan(
        self,
        *,
        start: datetime,
        end: datetime,
        category: str | None = None,
        source: str | None = None,
    ) -> WindowScan:
        params: dict[str, Any] = {
            "start": start,
            "end": end,
            "category": category,
            "source": source,
        }
        async with self._engine.connect() as conn:
            feed_rows = (
                await conn.execute(_SCOPE_FEEDS_SQL, {"category": category, "source": source})
            ).all()
            feeds = {row.id: _to_feed_info(row) for row in feed_rows}
            snapshots = (await conn.execute(_WINDOW_SNAPSHOTS_SQL, params)).scalar_one()
            rows = (await conn.execute(_WINDOW_SQL, params)).all()
        return WindowScan(
            feeds=list(feeds.values()),
            snapshots=snapshots,
            entries=[
                WindowEntry(
                    feed=feeds[row.feed_id],
                    item_id=row.item_id,
                    title=row.title,
                    url=row.url,
                    canonical_url=row.canonical_url,
                    excerpt=row.excerpt,
                    published_at=row.published_at,
                    extra=dict(row.extra or {}),
                    best_rank=row.best_rank,
                    peak_heat=row.peak_heat,
                    seen_from=row.seen_from,
                    seen_to=row.seen_to,
                    present_seconds=(
                        None if row.present_seconds is None else float(row.present_seconds)
                    ),
                )
                for row in rows
            ],
        )

    async def coverage(
        self,
        windows: Sequence[tuple[datetime, datetime]],
        *,
        category: str | None = None,
        source: str | None = None,
    ) -> list[int]:
        if not windows:
            return []
        async with self._engine.connect() as conn:
            rows = await conn.execute(
                _COVERAGE_SQL,
                {
                    "starts": [start for start, _ in windows],
                    "ends": [end for _, end in windows],
                    "category": category,
                    "source": source,
                },
            )
            return [row.entries for row in rows]
