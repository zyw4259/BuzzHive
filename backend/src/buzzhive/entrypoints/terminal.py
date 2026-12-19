"""命令行的显示宽度、表格、时间和热度。"""

import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from buzzhive.platform.settings import get_settings


def display_width(text: str) -> int:
    """终端显示宽度：中日韩字符占两格。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _fit(text: str, width: int) -> str:
    """截断或补空格到指定的显示宽度。"""
    out = ""
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if used + w > width - 1 and display_width(text) > width:
            out += "…"
            used += 1
            break
        out += ch
        used += w
    return out + " " * max(0, width - used)


def print_table(
    headers: Sequence[str], widths: Sequence[int], rows: Sequence[Sequence[str]]
) -> None:
    print("  ".join(_fit(h, w) for h, w in zip(headers, widths, strict=True)))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(_fit(cell, w) for cell, w in zip(row, widths, strict=True)).rstrip())


def local_time(moment: datetime | None) -> str:
    return (
        "-"
        if moment is None
        else moment.astimezone(ZoneInfo(get_settings().display_timezone)).strftime("%m-%d %H:%M")
    )


def format_heat(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 1e8:
        return f"{value / 1e8:.1f}亿"
    if value >= 1e4:
        return f"{value / 1e4:.1f}万"
    return f"{value:.0f}"


def format_interval(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    return f"{seconds // 60}m" if seconds >= 60 else f"{seconds}s"


def parse_moment(text: str) -> datetime:
    """解析 --at 参数。不带时区时按展示时区（默认北京时间）理解。"""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(get_settings().display_timezone))
    return moment.astimezone(UTC)
