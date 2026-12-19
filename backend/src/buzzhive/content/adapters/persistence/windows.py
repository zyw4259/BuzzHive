"""滚动榜、日报和周报共用的时间窗口查询。"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from buzzhive.content.adapters.persistence.feed_info import FEED_COLUMNS, to_feed_info
from buzzhive.content.application.ports import FeedInfo, RankSpan, WindowEntry, WindowScan

# 只有明确标记了周期的榜单（如 GitHub Trending）才限制刊期。
_SCOPE_FILTER = """
    f.in_catalog
    AND CASE WHEN CAST(:feed_slug AS text) IS NOT NULL THEN f.slug = :feed_slug
             ELSE f.config->>'section' IS NULL
                  AND (CAST(:cadence AS text) IS NULL OR f.config->>'since' IS NULL
                       OR f.config->>'since' = :cadence) END
    AND (CAST(:category AS text) IS NULL OR s.category = :category)
    AND (CAST(:source AS text) IS NULL OR s.slug = :source)
"""

# 正常调度最多放慢到基准间隔的四倍。超过这个间隔，没有证据支持继续外推。
_SCOPE_CTE = f"""
    scope AS (
        SELECT f.id, f.kind, f.base_interval_sec * interval '4 seconds' AS max_gap
        FROM feeds f JOIN sources s ON s.id = f.source_id
        WHERE {_SCOPE_FILTER}
    )
"""

_SCOPE_FEEDS_SQL = text(
    f"SELECT {FEED_COLUMNS} FROM feeds f JOIN sources s ON s.id = f.source_id "
    f"WHERE {_SCOPE_FILTER} ORDER BY f.id"
)

# 每次成功抓取都是一次观测。未变化时复用上次快照；空榜只结束上一段。
# 向前多看一个有效期以覆盖开窗时仍有效的榜单。先逐段裁剪，再聚合，不能用
# 首尾跨度去截累计时长。实际抓到的零时长点保留峰值，窗外带入的零时长点丢弃。
_WINDOW_SQL = text(
    f"""
    WITH {_SCOPE_CTE}, observations AS (
        SELECT DISTINCT rs.feed_id, rs.captured_at AS at, rs.captured_at AS snapshot_at, sc.max_gap
        FROM scope sc
        JOIN rank_snapshots rs
          ON rs.feed_id = sc.id AND rs.captured_at >= CAST(:start AS timestamptz) - sc.max_gap
         AND rs.captured_at < :end
        UNION ALL
        SELECT r.feed_id, r.finished_at,
               CASE WHEN r.outcome = 'unchanged' AND r.entry_count > 0 THEN
                   (SELECT max(rs.captured_at) FROM rank_snapshots rs
                    WHERE rs.feed_id = r.feed_id AND rs.captured_at <= r.finished_at)
               END, sc.max_gap
        FROM scope sc JOIN fetch_runs r ON r.feed_id = sc.id
        WHERE sc.kind = 'ranking' AND r.finished_at >= CAST(:start AS timestamptz) - sc.max_gap
          AND r.finished_at < :end
          AND (r.outcome = 'unchanged' OR (r.outcome = 'changed' AND r.entry_count = 0))
    ), times AS (
        SELECT feed_id, at, snapshot_at,
               least(lead(at, 1, :end) OVER (PARTITION BY feed_id ORDER BY at),
                     at + max_gap) AS to_at
        FROM observations
    ), batches AS (
        -- 同一快照可能被连续使用多次。先计算每次观测的截止点，再按快照查一次位次。
        -- 空榜参与上面的 lead 来结束上一段，本身没有位次，无需继续处理。
        SELECT feed_id, snapshot_at,
               array_agg(at ORDER BY at) AS ticks, array_agg(to_at ORDER BY at) AS ends
        FROM times t
        WHERE snapshot_at IS NOT NULL
        GROUP BY feed_id, snapshot_at
    ), segments AS (
        SELECT b.feed_id, rs.item_id, t.at, greatest(t.at, :start) AS from_at,
               least(t.to_at, fe.last_seen_at) AS to_at, rs.rank, rs.heat_value
        FROM batches b
        JOIN rank_snapshots rs ON rs.feed_id = b.feed_id AND rs.captured_at = b.snapshot_at
        JOIN feed_entries fe ON fe.feed_id = b.feed_id AND fe.item_id = rs.item_id
        CROSS JOIN LATERAL unnest(b.ticks, b.ends) AS t(at, to_at)
    ), ranks AS (
        SELECT feed_id, item_id, min(rank) AS best_rank, max(heat_value) AS peak_heat,
               min(from_at) AS first_at, max(to_at) AS last_at,
               array_agg(from_at ORDER BY at) AS starts,
               array_agg(to_at ORDER BY at) AS ends,
               array_agg(rank ORDER BY at) AS positions
        FROM segments
        WHERE to_at > from_at OR (to_at = from_at AND at >= :start)
        GROUP BY feed_id, item_id
    )
    SELECT r.feed_id, i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt,
           i.author, i.published_at, i.extra,
           r.first_at AS seen_from, r.last_at AS seen_to,
           r.starts, r.ends, r.positions, r.best_rank, r.peak_heat
    FROM ranks r JOIN items i ON i.id = r.item_id
    UNION ALL
    SELECT fe.feed_id, i.id AS item_id, i.title, i.url, i.canonical_url, i.excerpt,
           i.author, i.published_at, i.extra,
           fe.first_seen_at AS seen_from,
           least(fe.last_seen_at, :end) AS seen_to,
           NULL AS starts, NULL AS ends, NULL AS positions,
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
            rows = await conn.execute(
                _SCOPE_FEEDS_SQL,
                {"category": category, "source": source, "cadence": None, "feed_slug": None},
            )
            return [to_feed_info(row) for row in rows]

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
        params: dict[str, Any] = {
            "start": start,
            "end": end,
            "category": category,
            "source": source,
            "cadence": cadence,
            "feed_slug": feed_slug,
        }
        async with self._engine.connect() as conn:
            feed_rows = (await conn.execute(_SCOPE_FEEDS_SQL, params)).all()
            feeds = {row.id: to_feed_info(row) for row in feed_rows}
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
                    author=row.author,
                    seen_from=row.seen_from,
                    seen_to=row.seen_to,
                    spans=tuple(
                        RankSpan(a, b, rank)
                        for a, b, rank in zip(
                            row.starts or (), row.ends or (), row.positions or (), strict=True
                        )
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
        cadence: str | None = None,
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
                    "cadence": cadence,
                    "feed_slug": None,
                },
            )
            return [row.entries for row in rows]
