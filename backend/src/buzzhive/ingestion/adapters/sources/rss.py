"""通用 RSS / Atom 适配器。必填 url，可用 limit 限制条数。"""

import io
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import feedparser

from buzzhive.ingestion.adapters.sources._parsing import (
    clean,
    compact,
    opt_text,
    parse_records,
    strip_html,
)
from buzzhive.ingestion.adapters.sources.registry import register
from buzzhive.ingestion.application.ports import HttpClient
from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.errors import ParseDrift

_EXCERPT_LIMIT = 500


@register("rss")
class RssAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        response = await http.get(str(config["url"]))
        # 以字节流传入：feedparser 收到字符串时会先尝试把它当作 URL 或文件名打开，
        # 不能让外部返回的内容走到那条路径上。
        parsed: Any = feedparser.parse(io.BytesIO(response.text.encode("utf-8")))
        records: list[Any] = list(parsed.entries)
        if not records and (parsed.bozo or not parsed.version):
            raise ParseDrift(f"不是合法的 RSS/Atom：{parsed.get('bozo_exception', '未知格式')!r}")
        entries = parse_records(records, _build)
        return entries[: config.get("limit")]


def _build(record: Any) -> RawEntry:
    link = str(record["link"])
    parsed_time = record.get("published_parsed") or record.get("updated_parsed")
    published_at = datetime(*parsed_time[:6], tzinfo=UTC) if parsed_time else None
    tags = [str(tag["term"]) for tag in record.get("tags", []) if tag.get("term")]
    return RawEntry(
        external_id=str(record.get("id") or link),
        title=clean(strip_html(str(record["title"]))),
        url=link,
        excerpt=opt_text(strip_html(str(record.get("summary", ""))), _EXCERPT_LIMIT),
        author=opt_text(record.get("author")),
        published_at=published_at,
        extra=compact({"tags": tags or None}),
    )
