"""熔断器（纯逻辑，不可变值对象）。

状态机见设计文档 6.1 节：
CLOSED --连续失败达到阈值--> OPEN --冷却到期后放行一次探测--> HALF_OPEN
HALF_OPEN --成功--> CLOSED；HALF_OPEN --失败--> OPEN（冷却时间加倍，有上限）
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True, slots=True)
class BreakerPolicy:
    failure_threshold: int = 5
    base_cooldown: timedelta = timedelta(minutes=30)
    max_cooldown: timedelta = timedelta(hours=6)


DEFAULT_BREAKER_POLICY = BreakerPolicy()


@dataclass(frozen=True, slots=True)
class CircuitBreaker:
    state: BreakerState = BreakerState.CLOSED
    consecutive_failures: int = 0
    cooldown: timedelta | None = None  # 当前冷却时长，仅在非 CLOSED 状态有值
    retry_at: datetime | None = None  # 下一次允许探测的时间，仅在 OPEN 状态有值

    def begin_attempt(self) -> CircuitBreaker:
        """开始一次尝试。处于 OPEN 时，这次尝试就是探测，进入 HALF_OPEN。

        「到没到探测时间」由调度保证（OPEN 期间 Feed 的 next_run_at 等于 retry_at），
        所以这里不再判断时间；人工触发的抓取同样视为一次探测。
        """
        if self.state is BreakerState.OPEN:
            return replace(self, state=BreakerState.HALF_OPEN, retry_at=None)
        return self

    def on_success(self) -> CircuitBreaker:
        return CircuitBreaker()

    def on_failure(
        self, now: datetime, policy: BreakerPolicy = DEFAULT_BREAKER_POLICY
    ) -> CircuitBreaker:
        failures = self.consecutive_failures + 1

        if self.state is BreakerState.CLOSED:
            if failures < policy.failure_threshold:
                return replace(self, consecutive_failures=failures)
            cooldown = policy.base_cooldown
        else:
            # 探测失败（或熔断期间的人工尝试失败）：冷却时间加倍
            previous = self.cooldown or policy.base_cooldown
            cooldown = min(previous * 2, policy.max_cooldown)

        return CircuitBreaker(
            state=BreakerState.OPEN,
            consecutive_failures=failures,
            cooldown=cooldown,
            retry_at=now + cooldown,
        )

    @property
    def is_open(self) -> bool:
        return self.state is BreakerState.OPEN
