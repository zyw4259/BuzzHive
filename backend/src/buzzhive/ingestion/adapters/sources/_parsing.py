"""各适配器共用的解析工具。"""

import html
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.errors import ParseDrift

_MISSING = object()
_WHITESPACE = re.compile(r"\s+")
_TAG = re.compile(r"<[^>]+>")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_UNITS = {"万": 1e4, "w": 1e4, "W": 1e4, "亿": 1e8, "k": 1e3, "K": 1e3}


def dig(obj: Any, path: str) -> Any:
    """按点分路径取值：dig(d, "data.list.0.title")。空路径返回对象本身。

    任何一段不存在都抛 KeyError，由 parse_records 统一计为「这条记录解析失败」。
    """
    current = obj
    if not path:
        return current
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part, _MISSING)
        elif isinstance(current, list) and part.lstrip("-").isdigit():
            index = int(part)
            current = current[index] if -len(current) <= index < len(current) else _MISSING
        else:
            current = _MISSING
        if current is _MISSING:
            raise KeyError(path)
    return current


def dig_opt(obj: Any, path: str) -> Any:
    """同 dig，但路径不存在时返回 None。"""
    try:
        return dig(obj, path)
    except KeyError:
        return None


def expect_list(value: Any, where: str) -> list[Any]:
    """断言某个位置是列表；不是就说明对方的响应结构变了。"""
    if not isinstance(value, list):
        raise ParseDrift(f"{where} 应为列表，实际为 {type(value).__name__}")
    return value


def parse_records[T](
    records: Iterable[T],
    build: Callable[[T], RawEntry | None],
    *,
    max_skip_ratio: float = 0.2,
) -> list[RawEntry]:
    """把原始记录逐条转成 RawEntry。

    build 返回 None 表示「有意过滤」（如广告位），不计入失败；
    build 抛出取值或类型错误表示这条记录的结构不对，计入失败。
    失败比例超过阈值，说明不是个别脏数据而是整体改版，抛 ParseDrift。
    """
    entries: list[RawEntry] = []
    total = 0
    skipped = 0
    for record in records:
        total += 1
        try:
            entry = build(record)
        except KeyError, IndexError, TypeError, ValueError, AttributeError:
            skipped += 1
            continue
        if entry is None:
            total -= 1
            continue
        entries.append(entry)
    if total and skipped / total > max_skip_ratio:
        raise ParseDrift(f"{total} 条记录中有 {skipped} 条无法解析")
    return entries


def clean(text: object) -> str:
    """压缩空白并去掉首尾空格。"""
    return _WHITESPACE.sub(" ", str(text)).strip()


def opt_text(value: object, limit: int | None = None) -> str | None:
    """可选文本：空值或空串返回 None。"""
    if value is None:
        return None
    text = clean(value)
    if not text:
        return None
    return truncate(text, limit) if limit else text


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def strip_html(markup: str) -> str:
    return clean(html.unescape(_TAG.sub(" ", markup)))


def to_float(value: object) -> float | None:
    """宽松地转成数字，支持 "36,280"、"3.3w"、"1173 万热度" 这类写法。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).replace(",", "").strip()
    match = _NUMBER.search(text)
    if match is None:
        return None
    number = float(match.group())
    unit = text[match.end() :].lstrip()[:1]
    return number * _UNITS.get(unit, 1.0)


def to_int(value: object) -> int | None:
    number = to_float(value)
    return None if number is None else int(number)


def from_epoch(value: object, *, milliseconds: bool = False) -> datetime:
    seconds = float(str(value))
    if milliseconds:
        seconds /= 1000
    if seconds <= 0:
        raise ValueError("时间戳无效")
    return datetime.fromtimestamp(seconds, tz=UTC)


def from_local(text: object, pattern: str, tz: str) -> datetime:
    """把不带时区的本地时间字符串解析为带时区的时间。"""
    return datetime.strptime(str(text), pattern).replace(tzinfo=ZoneInfo(tz))


def compact(mapping: dict[str, Any]) -> dict[str, Any]:
    """去掉值为 None 的键。"""
    return {key: value for key, value in mapping.items() if value is not None}
