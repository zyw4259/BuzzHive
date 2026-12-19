"""实时榜、历史快照和检索。读操作不创建工作单元。"""

from datetime import datetime, timedelta
from itertools import groupby
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.content.adapters.persistence.feed_info import FEED_COLUMNS, to_feed_info
from buzzhive.content.application.ports import BoardEntry, BoardView, SearchHit, TimelineBucket
from buzzhive.shared.clock import Clock

_FEED_ID_SQL = text("SELECT id FROM feeds WHERE slug = :slug")

# LATERAL 让每个平台独立取前 N 条，外层仍在同一个数据库快照中读完整面墙。
# 单榜按 slug 精确选取，合并榜只读在目录中的全站榜，避免把板块第一当作全站第一。
# 合法空榜没有位次行，使用变为空榜的那次抓取时间参与上/下一份快照的查找。
# 每个 Feed 只查一次三个时间点。分开取极值可利用有序索引，避免逐条扫描历史再排序。
_BOARDS_SQL = text(
    f"""
    SELECT {FEED_COLUMNS}, b.*
    FROM feeds f JOIN sources s ON s.id = f.source_id
    LEFT JOIN LATERAL ((
    WITH cur AS MATERIALIZED (
        SELECT greatest(
            (SELECT max(captured_at) FROM rank_snapshots
             WHERE feed_id = f.id AND captured_at <= :at),
            (SELECT max(finished_at) FROM fetch_runs
             WHERE feed_id = f.id AND finished_at <= :at
               AND outcome = 'changed' AND entry_count = 0)
        ) AS at
        WHERE f.kind = 'ranking'
    ), adjacent AS MATERIALIZED (
        SELECT cur.at,
            greatest(
                (SELECT max(captured_at) FROM rank_snapshots
                 WHERE feed_id = f.id AND captured_at < cur.at),
                (SELECT max(finished_at) FROM fetch_runs WHERE feed_id = f.id
                 AND finished_at < cur.at AND outcome = 'changed' AND entry_count = 0)
            ) AS prev,
            least(
                (SELECT min(captured_at) FROM rank_snapshots
                 WHERE feed_id = f.id AND captured_at > cur.at),
                (SELECT min(finished_at) FROM fetch_runs WHERE feed_id = f.id
                 AND finished_at > cur.at AND outcome = 'changed' AND entry_count = 0)
            ) AS nxt
        FROM cur WHERE cur.at IS NOT NULL
    )
    SELECT a.at AS captured_at, a.prev AS previous_captured_at, a.nxt AS next_captured_at,
           sn.rank, p.rank AS previous_rank, sn.heat_value AS heat,
           i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt, i.author,
           i.published_at, i.extra,
           fe.first_seen_at, fe.best_rank
    FROM adjacent a
    LEFT JOIN rank_snapshots sn ON sn.feed_id = f.id AND sn.captured_at = a.at
    LEFT JOIN items i ON i.id = sn.item_id
    LEFT JOIN feed_entries fe ON fe.feed_id = sn.feed_id AND fe.item_id = sn.item_id
    LEFT JOIN rank_snapshots p
           ON p.feed_id = f.id AND p.captured_at = a.prev AND p.item_id = sn.item_id
    ORDER BY sn.rank
    LIMIT :limit
    ) UNION ALL (
    SELECT NULL::timestamptz AS captured_at, NULL::timestamptz AS previous_captured_at,
           NULL::timestamptz AS next_captured_at,
           NULL::int AS rank, NULL::int AS previous_rank, i.heat,
           i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt, i.author,
           i.published_at, i.extra,
           fe.first_seen_at, fe.best_rank
    FROM feed_entries fe
    JOIN items i ON i.id = fe.item_id
    WHERE f.kind = 'stream' AND fe.feed_id = f.id AND fe.first_seen_at <= :at
    ORDER BY coalesce(i.published_at, fe.first_seen_at) DESC, i.id DESC
    LIMIT :limit
    )) b ON true
    WHERE CASE WHEN CAST(:slug AS text) IS NOT NULL THEN f.slug = :slug
               ELSE f.in_catalog AND f.config->>'section' IS NULL END
    ORDER BY f.id, b.rank, coalesce(b.published_at, b.first_seen_at) DESC, b.item_id DESC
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
        views = await self._load(feed_slug, at, limit)
        return views[0] if views else None

    async def wall(self, *, at: datetime | None = None, limit: int = 10) -> list[BoardView]:
        return await self._load(None, at, limit)

    async def _load(self, slug: str | None, at: datetime | None, limit: int) -> list[BoardView]:
        params = {"slug": slug, "limit": limit, "at": at or self._clock.now()}
        async with self._engine.connect() as conn:
            rows = (await conn.execute(_BOARDS_SQL, params)).all()
        return [_board(list(group)) for _, group in groupby(rows, key=lambda row: row.id)]

    async def timeline(
        self, *, since: datetime, bucket: timedelta, feed_slug: str | None = None
    ) -> list[TimelineBucket] | None:
        async with self._engine.connect() as conn:
            feed_id: UUID | None = None
            if feed_slug is not None:
                feed_row = (await conn.execute(_FEED_ID_SQL, {"slug": feed_slug})).first()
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


def _board(rows: list[Row[Any]]) -> BoardView:
    # LEFT JOIN 保证每个 Feed 至少一行。空快照有时间戳，但无 item_id。
    first = rows[0]
    return BoardView(
        feed=to_feed_info(first),
        captured_at=first.captured_at,
        previous_captured_at=first.previous_captured_at,
        next_captured_at=first.next_captured_at,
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
