"""知乎热榜（公开 JSON 接口，接入层级 T3）。"""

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

_URL = "https://api.zhihu.com/topstory/hot-list"
_EXCERPT_LIMIT = 500


@register("zhihu_hot")
class ZhihuHotAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        response = await http.get(_URL)
        records = expect_list(dig_opt(response.json(), "data"), "data")
        return parse_records(records, _build)


def _build(record: Any) -> RawEntry:
    target = record["target"]
    question_id = str(target["id"])
    return RawEntry(
        external_id=question_id,
        title=clean(target["title"]),
        url=f"https://www.zhihu.com/question/{question_id}",
        heat=to_float(record.get("detail_text")),  # 形如 "1173 万热度"
        excerpt=opt_text(target.get("excerpt"), _EXCERPT_LIMIT),
        extra=compact(
            {
                "answers": target.get("answer_count"),
                "followers": target.get("follower_count"),
            }
        ),
    )
