"""微博热搜（公开 JSON 接口，接入层级 T3）。

该接口不带 Referer 会返回 403，所以请求头里带上微博站点自身的地址。
"""

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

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

_URL = "https://weibo.com/ajax/side/hotSearch"
_HEADERS = {"Referer": "https://weibo.com/"}


@register("weibo_hot")
class WeiboHotAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        response = await http.get(_URL, headers=_HEADERS)
        records = expect_list(dig_opt(response.json(), "data.realtime"), "data.realtime")
        return parse_records(records, _build)


def _build(record: Any) -> RawEntry | None:
    if record.get("is_ad"):
        return None  # 榜单里穿插的广告位
    word = clean(record["word"])
    topic = str(record.get("word_scheme") or f"#{word}#")
    return RawEntry(
        external_id=word,
        title=clean(record.get("note") or word),
        url=f"https://s.weibo.com/weibo?q={quote(topic, safe='')}",
        heat=to_float(record.get("num")),
        extra=compact({"label": opt_text(record.get("label_name") or record.get("icon_desc"))}),
    )
