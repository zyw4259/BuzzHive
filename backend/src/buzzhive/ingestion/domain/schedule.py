"""自适应调度策略（纯逻辑）。

内容没变就逐步放慢，一变就恢复基准周期；失败则指数退避。
效果：对慢榜少打扰，对快榜保持新鲜。
"""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True, slots=True)
class SchedulePolicy:
    growth: float = 1.5  # 内容不变时，周期每次乘以该系数
    max_multiplier: float = 4.0  # 周期最长拉到基准的多少倍
    failure_backoff_cap: timedelta = timedelta(minutes=30)

    def after_changed(self, base: timedelta) -> timedelta:
        return base

    def after_unchanged(self, base: timedelta, current: timedelta) -> timedelta:
        return min(current * self.growth, base * self.max_multiplier)

    def after_failure(self, base: timedelta, consecutive_failures: int) -> timedelta:
        """第 n 次连续失败后等多久再试：base · 2^(n-1)，封顶。

        封顶值不低于基准周期，保证失败后的重试不会比正常抓取更频繁。
        """
        exponent = max(0, consecutive_failures - 1)
        cap = max(base, self.failure_backoff_cap)
        return min(base * (2**exponent), cap)


DEFAULT_SCHEDULE_POLICY = SchedulePolicy()
