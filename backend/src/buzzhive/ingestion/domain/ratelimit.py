"""令牌桶限速器（纯逻辑）。

不自己睡眠，只回答「这次请求需要等多久」，由调用方决定如何等待。
这样既能用假时间做确定性测试，也不依赖任何事件循环。
"""

from dataclasses import dataclass, field


@dataclass(slots=True)
class TokenBucket:
    rate: float  # 每秒补充的令牌数
    capacity: float  # 桶容量，即允许的瞬时突发量
    _tokens: float = field(init=False)
    _updated: float | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        if self.rate <= 0 or self.capacity < 1:
            raise ValueError("rate 必须为正，capacity 至少为 1")
        self._tokens = self.capacity

    def reserve(self, now: float) -> float:
        """占用一个令牌，返回需要等待的秒数（0 表示可以立即发出）。

        令牌数允许为负，表示已经预支：并发的调用方会依次得到递增的等待时间，
        于是自然排成队，而不是一起醒来再争抢。
        `now` 是单调时钟的读数（秒）。
        """
        if self._updated is not None:
            elapsed = max(0.0, now - self._updated)
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
        self._updated = now

        self._tokens -= 1.0
        if self._tokens >= 0:
            return 0.0
        return -self._tokens / self.rate
