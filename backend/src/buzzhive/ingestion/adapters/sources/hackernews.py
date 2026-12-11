"""Hacker News 首页榜单，使用官方 Firebase API（接入层级 T1）。

官方接口先给出有序的帖子 ID 列表，再逐个取详情，所以一次抓取是 1 + N 个请求。
配置：limit（默认 30）。
"""

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from buzzhive.ingestion.adapters.sources._parsing import (
    clean,
    compact,
    expect_list,
    from_epoch,
    opt_text,
    parse_records,
    to_float,
)
from buzzhive.ingestion.adapters.sources.registry import register
from buzzhive.ingestion.application.ports import HttpClient
from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.errors import SourceError

_API = "https://hacker-news.firebaseio.com/v0"
_SITE = "https://news.ycombinator.com"
_CONCURRENCY = 8


@register("hackernews")
class HackerNewsAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        limit = int(config.get("limit", 30))
        top = await http.get(f"{_API}/topstories.json")
        ids = expect_list(top.json(), "topstories")[:limit]

        semaphore = asyncio.Semaphore(_CONCURRENCY)

        async def load(item_id: object) -> Any:
            async with semaphore:
                try:
                    return (await http.get(f"{_API}/item/{item_id}.json")).json()
                except SourceError as exc:
                    return exc  # 个别详情取不到不影响整榜，交给 parse_records 按失败比例判断

        items = await asyncio.gather(*(load(item_id) for item_id in ids))
        return parse_records(items, _build)


def _build(item: Any) -> RawEntry | None:
    if isinstance(item, SourceError):
        raise ValueError(str(item))
    if item is None or item.get("deleted") or item.get("dead"):
        return None  # 已删除的帖子，接口会返回 null 或带标记的空壳
    discussion = f"{_SITE}/item?id={item['id']}"
    return RawEntry(
        external_id=str(item["id"]),
        title=clean(item["title"]),
        url=str(item.get("url") or discussion),
        heat=to_float(item.get("score")),
        author=opt_text(item.get("by")),
        published_at=from_epoch(item["time"]),
        extra=compact(
            {
                "comments": item.get("descendants"),
                "discussion_url": discussion,
                "type": item.get("type"),
            }
        ),
    )
