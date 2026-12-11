"""百度热搜（公开 JSON 接口，接入层级 T3）。该接口不提供热度数值，只有位次。"""

from collections.abc import Mapping, Sequence
from typing import Any

from buzzhive.ingestion.adapters.sources._parsing import (
    clean,
    compact,
    dig_opt,
    expect_list,
    opt_text,
    parse_records,
    to_float,
)
from buzzhive.ingestion.adapters.sources.registry import register
from buzzhive.ingestion.application.ports import HttpClient
from buzzhive.ingestion.domain.entry import RawEntry

_URL = "https://top.baidu.com/api/board"
_PARAMS = {"platform": "wise", "tab": "realtime"}


@register("baidu_hot")
class BaiduHotAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        response = await http.get(_URL, params=_PARAMS)
        records = expect_list(
            dig_opt(response.json(), "data.cards.0.content.0.content"),
            "data.cards.0.content.0.content",
        )
        return parse_records(records, _build)


def _build(record: Any) -> RawEntry | None:
    if record.get("isTop"):
        return None  # 置顶条目不参与排名
    word = clean(record["word"])
    return RawEntry(
        external_id=word,
        title=word,
        url=str(record["url"]),
        heat=to_float(record.get("hotScore")),
        excerpt=opt_text(record.get("desc")),
        extra=compact({"label": opt_text(record.get("newHotName"))}),
    )
