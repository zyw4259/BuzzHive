"""财经快讯：新浪财经 7×24 与华尔街见闻（公开 JSON 接口，接入层级 T3）。

快讯通常没有独立标题，正文开头的【……】就是标题；没有的话取正文开头一段。
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from buzzhive.ingestion.adapters.sources._parsing import (
    clean,
    compact,
    dig_opt,
    expect_list,
    from_epoch,
    from_local,
    opt_text,
    parse_records,
    strip_html,
    truncate,
)
from buzzhive.ingestion.adapters.sources.registry import register
from buzzhive.ingestion.application.ports import HttpClient
from buzzhive.ingestion.domain.entry import RawEntry

_BRACKET_TITLE = re.compile(r"^\s*【([^】]{2,80})】")
_TITLE_LIMIT = 60
_EXCERPT_LIMIT = 500


def headline(text: str) -> str:
    """从快讯正文里提取标题。"""
    match = _BRACKET_TITLE.match(text)
    if match:
        return clean(match.group(1))
    return truncate(clean(text), _TITLE_LIMIT)


# ---------------------------------------------------------------- 新浪财经 7×24

_SINA_URL = "https://zhibo.sina.com.cn/api/zhibo/feed"
_SINA_PAGE = "https://finance.sina.com.cn/7x24/"


@register("sina_finance_live")
class SinaFinanceLiveAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        params = {
            "page": "1",
            "page_size": str(config.get("page_size", 30)),
            "zhibo_id": str(config.get("zhibo_id", 152)),
        }
        response = await http.get(_SINA_URL, params=params)
        records = expect_list(
            dig_opt(response.json(), "result.data.feed.list"), "result.data.feed.list"
        )
        return parse_records(records, _build_sina)


def _build_sina(record: Any) -> RawEntry:
    text = strip_html(str(record["rich_text"]))
    tags = [str(tag["name"]) for tag in record.get("tag") or [] if tag.get("name")]
    return RawEntry(
        external_id=str(record["id"]),
        title=headline(text),
        # 多数快讯没有独立的详情页，此时链接到 7×24 频道页
        url=str(record.get("docurl") or _SINA_PAGE),
        excerpt=opt_text(text, _EXCERPT_LIMIT),
        published_at=from_local(record["create_time"], "%Y-%m-%d %H:%M:%S", "Asia/Shanghai"),
        extra=compact({"tags": tags or None, "important": bool(record.get("is_focus")) or None}),
    )


# ---------------------------------------------------------------- 华尔街见闻

_WSCN_URL = "https://api-one-wscn.awtmt.com/apiv1/content/lives"


@register("wallstreetcn_live")
class WallstreetcnLiveAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        params = {
            "channel": str(config.get("channel", "global-channel")),
            "client": "pc",
            "limit": str(config.get("limit", 30)),
        }
        response = await http.get(_WSCN_URL, params=params)
        records = expect_list(dig_opt(response.json(), "data.items"), "data.items")
        return parse_records(records, _build_wscn)


def _build_wscn(record: Any) -> RawEntry:
    text = clean(record.get("content_text") or strip_html(str(record.get("content", ""))))
    title = clean(record.get("title") or "") or headline(text)
    score = record.get("score")
    return RawEntry(
        external_id=str(record["id"]),
        title=title,
        url=str(record["uri"]),
        excerpt=opt_text(text, _EXCERPT_LIMIT),
        author=opt_text(dig_opt(record, "author.display_name")),
        published_at=from_epoch(record["display_time"]),
        # score 是平台给的重要程度：1 普通，2 及以上为重要
        extra=compact(
            {
                "importance": score,
                "important": (True if isinstance(score, int) and score >= 2 else None),
            }
        ),
    )
