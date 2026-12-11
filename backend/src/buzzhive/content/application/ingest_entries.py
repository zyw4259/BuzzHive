"""用例：把一次抓取的结果入库。订阅采集上下文的 FeedFetched 事件。"""

import logging

from buzzhive.content.application.ports import BoardRow, ContentUowFactory
from buzzhive.content.domain.normalize import ItemDraft, normalize_entry
from buzzhive.content.events import ItemsIngested
from buzzhive.ingestion.events import FeedFetched
from buzzhive.shared.types import FeedKind

log = logging.getLogger(__name__)

CONSUMER = "content.ingest_entries"


class IngestEntries:
    """标准化 → 按唯一键写入条目（去重）→ 更新在榜记录 → 写榜单快照。

    整个处理在一个事务里完成，并且幂等：
    同一个事件被投递两次，第二次会在 claim_event 处直接返回。
    """

    def __init__(self, *, uow_factory: ContentUowFactory) -> None:
        self._uow_factory = uow_factory

    async def handle(self, event: FeedFetched) -> None:
        drafts = _normalize(event)

        async with self._uow_factory() as uow:
            if not await uow.claim_event(CONSUMER, event.event_id):
                log.debug("事件已处理过，跳过 id=%s", event.event_id)
                return

            upserted = await uow.items.upsert_many(
                event.source_id, event.item_type, drafts, event.captured_at
            )
            ids = {item.external_id: item.id for item in upserted}
            rows = [
                BoardRow(item_id=ids[draft.external_id], rank=draft.rank, heat=draft.heat)
                for draft in drafts
            ]
            await uow.boards.touch_entries(event.feed_id, rows, event.captured_at)

            # 只有榜单的成员或位次变了才写新快照；热度的细微变化已经更新在条目上。
            if event.kind is FeedKind.RANKING and event.changed:
                await uow.boards.add_snapshot(event.feed_id, event.captured_at, rows)

            new_ids = [item.id for item in upserted if item.inserted]
            if new_ids:
                uow.add_event(
                    ItemsIngested(
                        occurred_at=event.captured_at,
                        feed_id=event.feed_id,
                        feed_slug=event.feed_slug,
                        captured_at=event.captured_at,
                        item_ids=new_ids,
                    )
                )
            await uow.commit()

        log.info(
            "ingest %s entries=%d new=%d snapshot=%s",
            event.feed_slug,
            len(drafts),
            len(new_ids),
            event.kind is FeedKind.RANKING and event.changed,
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
