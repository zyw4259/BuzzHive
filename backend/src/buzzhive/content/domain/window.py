"""按时间合并各平台的位次信号。时间使用 UTC，日期边界由调用方按当地零点提供。"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise

from buzzhive.content.domain.stories import fused_score


@dataclass(frozen=True, slots=True)
class Signal:
    source: str
    start: datetime
    end: datetime  # 半开区间；start == end 表示一次观测，不推断时长
    score: float


@dataclass(frozen=True, slots=True)
class DayScore:
    start: datetime
    peak: float
    hours: float
    score: float


def score_days(signals: Sequence[Signal], bounds: Sequence[datetime]) -> list[DayScore]:
    """只返回有观测的自然日。跨午夜的同一段，在两天各算自己的部分。"""
    days: list[DayScore] = []
    for start, end in pairwise(bounds):
        events: defaultdict[datetime, list[Signal]] = defaultdict(list)
        for signal in signals:
            if signal.start >= end or (signal.start < start and signal.end <= start):
                continue
            events[max(start, signal.start)].append(signal)
            events[min(end, signal.end)]  # 离榜也改变有效平台集合
        if not events:
            continue

        # 两个变化点之间位次不变。同一平台取最大值；时间取并集，不叠加多平台时长。
        active: list[Signal] = []
        peak = seconds = area = 0.0
        times = sorted(events)
        for at, until in pairwise([*times, end]):
            active = [s for s in active if s.end > at]
            active.extend(events[at])
            peak = max(peak, fused_score((s.source, s.score) for s in active))
            # 快讯和末次观测可以贡献当时的峰值，但不能把分数延续到下个变化点。
            ongoing = fused_score((s.source, s.score) for s in active if s.end > at)
            if ongoing:
                duration = (until - at).total_seconds()
                seconds += duration
                area += ongoing * duration

        reach = fused_score((s.source, s.score) for batch in events.values() for s in batch)
        mean = area / (end - start).total_seconds()
        # 峰值保留突发事件，积分奖励持续的高位，错时传播只影响覆盖分。
        score = 0.45 * peak + 0.35 * mean + 0.20 * reach
        days.append(DayScore(start, peak, seconds / 3600, score))
    return days


def window_score(days: Sequence[DayScore]) -> float:
    """日报就是当天得分。周报保留最强一天，其余六天各加 1/6，避免慢榜垄断。"""
    best = max(day.score for day in days)
    return best + (sum(day.score for day in days) - best) / 6
