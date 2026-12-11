"""声明式 JSON 适配器。

结构规整的 JSON 接口不需要写代码，在 catalog.yaml 里声明「列表在哪、字段怎么映射」即可：

    adapter: json
    config:
      url: https://www.v2ex.com/api/topics/hot.json
      items: ""                       # 列表所在的点分路径，空串表示根
      fields:
        external_id: id               # 直接写路径
        title: title
        url: {template: "https://example.com/post/{id}"}      # 模板，花括号内是路径
        published_at: {path: created, format: epoch_s}        # 带格式转换
      extra:
        replies: replies

字段规格的三种写法：
- 字符串：点分路径。
- {template: "..."}：模板。`{a.b}` 替换为该路径的值，`{a.b|quote}` 额外做 URL 编码。
- {path: "...", format: ...}：取值后转换。format 可为 number、epoch_s、epoch_ms、
  datetime（需同时给 pattern 与 tz）。
"""

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import quote

from buzzhive.ingestion.adapters.sources._parsing import (
    clean,
    compact,
    dig,
    dig_opt,
    expect_list,
    from_epoch,
    from_local,
    opt_text,
    parse_records,
    to_float,
)
from buzzhive.ingestion.adapters.sources.registry import register
from buzzhive.ingestion.application.ports import HttpClient
from buzzhive.ingestion.domain.entry import RawEntry

_PLACEHOLDER = re.compile(r"\{([^{}|]+)(\|quote)?\}")
_EXCERPT_LIMIT = 500


@register("json")
class JsonApiAdapter:
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]:
        response = await http.get(
            str(config["url"]),
            params=_str_mapping(config.get("params")),
            headers=_str_mapping(config.get("headers")),
        )
        items_path = str(config.get("items", ""))
        records = expect_list(dig_opt(response.json(), items_path), f"路径 {items_path!r}")
        fields: Mapping[str, Any] = config["fields"]
        extra: Mapping[str, Any] = config.get("extra") or {}
        return parse_records(records, lambda record: _build(record, fields, extra))


def _build(record: Any, fields: Mapping[str, Any], extra: Mapping[str, Any]) -> RawEntry:
    def required(name: str) -> Any:
        value = _resolve(record, fields[name])
        if value is None or value == "":
            raise KeyError(name)
        return value

    def optional(name: str) -> Any:
        return _resolve(record, fields[name]) if name in fields else None

    published_at = optional("published_at")
    return RawEntry(
        external_id=str(required("external_id")),
        title=clean(required("title")),
        url=str(required("url")),
        heat=to_float(optional("heat")),
        excerpt=opt_text(optional("excerpt"), _EXCERPT_LIMIT),
        author=opt_text(optional("author")),
        published_at=published_at if isinstance(published_at, datetime) else None,
        extra=compact({name: _resolve(record, spec) for name, spec in extra.items()}),
    )


def _resolve(record: Any, spec: Any) -> Any:
    if isinstance(spec, str):
        return dig_opt(record, spec)
    if not isinstance(spec, Mapping):
        raise TypeError(f"字段规格应为字符串或映射：{spec!r}")

    if "template" in spec:

        def substitute(match: re.Match[str]) -> str:
            value = str(dig(record, match.group(1)))  # 路径不存在抛 KeyError，这条记录作废
            return quote(value, safe="") if match.group(2) else value

        return _PLACEHOLDER.sub(substitute, str(spec["template"]))

    value = dig_opt(record, str(spec["path"]))
    if value is None or value == "":
        return None
    match spec.get("format"):
        case None:
            return value
        case "number":
            return to_float(value)
        case "epoch_s":
            return from_epoch(value)
        case "epoch_ms":
            return from_epoch(value, milliseconds=True)
        case "datetime":
            return from_local(value, str(spec["pattern"]), str(spec["tz"]))
        case other:
            raise TypeError(f"未知的 format：{other!r}")


def _str_mapping(value: Any) -> dict[str, str] | None:
    if not value:
        return None
    return {str(k): str(v) for k, v in dict(value).items()}
