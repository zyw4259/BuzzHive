"""档期：一篇解读覆盖的时间段（设计文档 6.5 节）。

日报覆盖当地时区的一个自然日，周报覆盖一个 ISO 周（周一到周日）。
档期的键写进数据库和网址：日报是日期（2026-12-12），周报是 ISO 周（2026-W50）。
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Self
from zoneinfo import ZoneInfo

_WEEK_KEY = re.compile(r"^(\d{4})-W(\d{2})$")
_WEEKDAYS = "一二三四五六日"


class EditionKind(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"


@dataclass(frozen=True, slots=True)
class Period:
    kind: EditionKind
    key: str
    first_day: date  # 当地日期：这一期的第一天
    last_day: date  # 当地日期：这一期的最后一天（日报与 first_day 相同）
    start: datetime  # 窗口起点（UTC），含
    end: datetime  # 窗口终点（UTC），不含

    @classmethod
    def parse(cls, kind: EditionKind, key: str, tz: ZoneInfo) -> Self:
        """从键还原。键写得不对时抛 ValueError。"""
        if kind is EditionKind.DAILY:
            if len(key) != 10:
                raise ValueError(f"日报的档期要写成 2026-12-12 这样：{key!r}")
            return cls._spanning(kind, date.fromisoformat(key), 1, tz)
        match = _WEEK_KEY.match(key)
        if match is None:
            raise ValueError(f"周报的档期要写成 2026-W50 这样：{key!r}")
        monday = date.fromisocalendar(int(match[1]), int(match[2]), 1)
        return cls._spanning(kind, monday, 7, tz)

    @classmethod
    def containing(cls, kind: EditionKind, moment: datetime, tz: ZoneInfo) -> Self:
        """某一时刻所在的那一期。"""
        day = moment.astimezone(tz).date()
        if kind is EditionKind.DAILY:
            return cls._spanning(kind, day, 1, tz)
        return cls._spanning(kind, day - timedelta(days=day.weekday()), 7, tz)

    @classmethod
    def _spanning(cls, kind: EditionKind, first: date, days: int, tz: ZoneInfo) -> Self:
        last = first + timedelta(days=days - 1)
        if kind is EditionKind.DAILY:
            key = first.isoformat()
        else:
            year, week, _ = first.isocalendar()
            key = f"{year}-W{week:02d}"
        # 用当地的零点换算成 UTC，而不是加 24 小时：有夏令时的时区里一天未必是 24 小时
        return cls(
            kind=kind,
            key=key,
            first_day=first,
            last_day=last,
            start=datetime.combine(first, time.min, tz).astimezone(UTC),
            end=datetime.combine(last + timedelta(days=1), time.min, tz).astimezone(UTC),
        )

    def previous(self, tz: ZoneInfo) -> Period:
        """上一期。"""
        days = (self.last_day - self.first_day).days + 1
        return Period._spanning(self.kind, self.first_day - timedelta(days=days), days, tz)

    def days(self, tz: ZoneInfo) -> list[Period]:
        """这一期里的每一天，各是一个日报的档期。"""
        count = (self.last_day - self.first_day).days + 1
        return [
            Period._spanning(EditionKind.DAILY, self.first_day + timedelta(days=offset), 1, tz)
            for offset in range(count)
        ]

    def cutoff(self, now: datetime) -> datetime:
        """素材截至的时刻：档期已经结束就是终点，否则是现在。"""
        return min(self.end, now)

    def closed(self, now: datetime) -> bool:
        """档期是否已经结束。结束之后生成的才是定稿。"""
        return now >= self.end

    @property
    def label(self) -> str:
        """给人看的写法：2026年12月12日 星期六；2026年第50周（12月7日至12月13日）。"""
        first, last = self.first_day, self.last_day
        if self.kind is EditionKind.DAILY:
            return f"{first.year}年{first.month}月{first.day}日 星期{_WEEKDAYS[first.weekday()]}"
        year, week, _ = first.isocalendar()
        return f"{year}年第{week}周（{first.month}月{first.day}日至{last.month}月{last.day}日）"


def day_label(day: date) -> str:
    """12月12日 周六。"""
    return f"{day.month}月{day.day}日 周{_WEEKDAYS[day.weekday()]}"
