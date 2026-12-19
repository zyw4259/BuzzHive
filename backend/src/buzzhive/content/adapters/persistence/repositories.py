"""内容写入。条目与在榜记录可重复投递，也可乱序到达。"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import case, func, literal_column
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from buzzhive.content.adapters.persistence.tables import feed_entries, items, rank_snapshots
from buzzhive.content.application.ports import BoardRow, UpsertedItem
from buzzhive.content.domain.normalize import ItemDraft
from buzzhive.shared.ids import new_id
from buzzhive.shared.types import ItemType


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
        # 中继重试会打乱到达顺序。旧观测可以补空值，但不能覆盖更新的正文和热度。
        latest = new.last_seen_at >= items.c.last_seen_at
        stmt = stmt.on_conflict_do_update(
            index_elements=[items.c.source_id, items.c.external_id],
            set_={
                **{
                    field: func.coalesce(
                        case((latest, new[field]), else_=items.c[field]), items.c[field], new[field]
                    )
                    for field in (
                        "title",
                        "url",
                        "canonical_url",
                        "excerpt",
                        "author",
                        "heat",
                        "extra",
                    )
                },
                "published_at": func.coalesce(items.c.published_at, new.published_at),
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
                    "last_rank": case(
                        (new.last_seen_at >= feed_entries.c.last_seen_at, new.last_rank),
                        else_=feed_entries.c.last_rank,
                    ),
                },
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
