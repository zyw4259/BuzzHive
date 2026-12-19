"""用例：把一次抓取的结果入库。订阅采集上下文的 FeedFetched 事件。"""

import logging

from buzzhive.content.application.ports import BoardRepository, BoardRow, ItemRepository
from buzzhive.content.domain.normalize import ItemDraft, normalize_entry
from buzzhive.content.events import ItemsIngested
from buzzhive.ingestion.events import FeedFetched
from buzzhive.shared.types import FeedKind

log = logging.getLogger(__name__)


async def ingest_entries(
    event: FeedFetched, items: ItemRepository, boards: BoardRepository
) -> ItemsIngested | None:
    """将一次观测写入中继提供的事务，返回需要一同提交的后续事件。"""
    drafts = _normalize(event)
    upserted = await items.upsert_many(event.source_id, event.item_type, drafts, event.captured_at)
    ids = {item.external_id: item.id for item in upserted}
    rows = [BoardRow(item_id=ids[d.external_id], rank=d.rank, heat=d.heat) for d in drafts]
    await boards.touch_entries(event.feed_id, rows, event.captured_at)
    snapshot = event.kind is FeedKind.RANKING and event.changed
    if snapshot:
        await boards.add_snapshot(event.feed_id, event.captured_at, rows)

    new_ids = [item.id for item in upserted if item.inserted]
    log.info(
        "ingest %s entries=%d new=%d snapshot=%s",
        event.feed_slug,
        len(drafts),
        len(new_ids),
        snapshot,
    )
    if not new_ids:
        return None
    return ItemsIngested(
        occurred_at=event.captured_at,
        feed_id=event.feed_id,
        feed_slug=event.feed_slug,
        captured_at=event.captured_at,
        item_ids=new_ids,
    )


def _normalize(event: FeedFetched) -> list[ItemDraft]:
    drafts: list[ItemDraft] = []
    seen: set[str] = set()
    for entry in event.entries:
        draft = normalize_entry(
            external_id=entry.external_id,
            title=entry.title,
            url=entry.url,
            rank=entry.rank,
            heat=entry.heat,
            excerpt=entry.excerpt,
            author=entry.author,
            published_at=entry.published_at,
            extra=entry.extra,
        )
        # 一条 INSERT ... ON CONFLICT 不能两次命中同一行，这里再防一道。
        if draft.external_id in seen:
            continue
        seen.add(draft.external_id)
        drafts.append(draft)
    return drafts
