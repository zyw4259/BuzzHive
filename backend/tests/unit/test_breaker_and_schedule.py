"""熔断器、自适应调度、Feed 聚合根的单元测试与性质测试。全部是纯逻辑，不碰 I/O。"""

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from buzzhive.ingestion.domain.breaker import BreakerPolicy, BreakerState, CircuitBreaker
from buzzhive.ingestion.domain.feed import Feed
from buzzhive.ingestion.domain.schedule import SchedulePolicy
from buzzhive.shared.ids import new_id
from buzzhive.shared.types import FeedKind, ItemType

T0 = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
POLICY = BreakerPolicy()


def make_feed(interval: timedelta = timedelta(minutes=10)) -> Feed:
    return Feed(
        id=new_id(),
        source_id=new_id(),
        source_slug="demo",
        slug="demo-hot",
        name="演示榜单",
        kind=FeedKind.RANKING,
        item_type=ItemType.HOT_TOPIC,
        adapter="json",
        config={},
        base_interval=interval,
        current_interval=interval,
        min_entries=1,
        enabled=True,
        next_run_at=T0,
    )


# ---------------------------------------------------------------- 熔断器


def test_breaker_opens_after_threshold_failures() -> None:
    breaker = CircuitBreaker()
    for _ in range(POLICY.failure_threshold - 1):
        breaker = breaker.on_failure(T0)
        assert breaker.state is BreakerState.CLOSED
    breaker = breaker.on_failure(T0)
    assert breaker.state is BreakerState.OPEN
    assert breaker.retry_at == T0 + POLICY.base_cooldown


def test_breaker_probe_success_closes_and_resets() -> None:
    breaker = CircuitBreaker()
    for _ in range(POLICY.failure_threshold):
        breaker = breaker.on_failure(T0)
    breaker = breaker.begin_attempt()
    assert breaker.state is BreakerState.HALF_OPEN
    assert breaker.on_success() == CircuitBreaker()


def test_breaker_probe_failure_doubles_cooldown_up_to_cap() -> None:
    breaker = CircuitBreaker()
    for _ in range(POLICY.failure_threshold):
        breaker = breaker.on_failure(T0)

    cooldowns = [breaker.cooldown]
    for _ in range(6):
        breaker = breaker.begin_attempt().on_failure(T0)
        assert breaker.state is BreakerState.OPEN
        cooldowns.append(breaker.cooldown)

    assert cooldowns[:4] == [
        timedelta(minutes=30),
        timedelta(hours=1),
        timedelta(hours=2),
        timedelta(hours=4),
    ]
    assert cooldowns[-1] == POLICY.max_cooldown  # 封顶 6 小时


@given(st.lists(st.booleans(), max_size=60))
def test_breaker_invariants_hold_for_any_outcome_sequence(outcomes: list[bool]) -> None:
    """任意的成功/失败序列下，熔断器的状态始终自洽。"""
    breaker = CircuitBreaker()
    now = T0
    for success in outcomes:
        breaker = breaker.begin_attempt()
        breaker = breaker.on_success() if success else breaker.on_failure(now)
        now += timedelta(minutes=1)

        if success:
            assert breaker == CircuitBreaker()
        if breaker.state is BreakerState.CLOSED:
            assert breaker.consecutive_failures < POLICY.failure_threshold
            assert breaker.retry_at is None
        if breaker.state is BreakerState.OPEN:
            assert breaker.retry_at is not None
            assert breaker.cooldown is not None
            assert POLICY.base_cooldown <= breaker.cooldown <= POLICY.max_cooldown
        # 两次尝试之间不会停在 HALF_OPEN：探测要么成功要么失败
        assert breaker.state is not BreakerState.HALF_OPEN


# ---------------------------------------------------------------- 调度策略

intervals = st.integers(min_value=30, max_value=6 * 3600).map(lambda s: timedelta(seconds=s))


@given(base=intervals, steps=st.integers(min_value=0, max_value=20))
def test_unchanged_interval_grows_but_never_beyond_cap(base: timedelta, steps: int) -> None:
    policy = SchedulePolicy()
    current = base
    for _ in range(steps):
        following = policy.after_unchanged(base, current)
        assert current <= following <= base * policy.max_multiplier
        current = following


@given(base=intervals, failures=st.integers(min_value=1, max_value=30))
def test_failure_backoff_is_monotonic_and_never_faster_than_base(
    base: timedelta, failures: int
) -> None:
    policy = SchedulePolicy()
    delay = policy.after_failure(base, failures)
    assert delay >= base  # 失败后的重试不会比正常抓取更频繁
    assert delay <= max(base, policy.failure_backoff_cap)
    assert policy.after_failure(base, failures + 1) >= delay


# ---------------------------------------------------------------- Feed 聚合根


def test_feed_slows_down_when_content_is_unchanged_and_resets_on_change() -> None:
    feed = make_feed(timedelta(minutes=10))

    assert feed.record_success(T0, "hash-a") is True  # 第一次总算「变了」
    assert feed.next_run_at == T0 + timedelta(minutes=10)

    assert feed.record_success(T0, "hash-a") is False
    assert feed.current_interval == timedelta(minutes=15)
    assert feed.record_success(T0, "hash-a") is False
    assert feed.current_interval == timedelta(minutes=22, seconds=30)
    for _ in range(10):
        feed.record_success(T0, "hash-a")
    assert feed.current_interval == timedelta(minutes=40)  # 最长拉到基准的 4 倍

    assert feed.record_success(T0, "hash-b") is True
    assert feed.current_interval == timedelta(minutes=10)
    assert feed.unchanged_streak == 0


def test_feed_failure_backs_off_then_opens_breaker_once() -> None:
    feed = make_feed(timedelta(minutes=5))
    opened_flags: list[bool] = []
    delays: list[timedelta] = []
    for _ in range(5):
        feed.begin_attempt()
        opened_flags.append(feed.record_failure(T0, "HTTP 503"))
        delays.append(feed.next_run_at - T0)

    # 5、10、20、30 分钟（封顶），第 5 次熔断，等待 30 分钟冷却
    assert delays == [timedelta(minutes=m) for m in (5, 10, 20, 30, 30)]
    assert opened_flags == [False, False, False, False, True]
    assert feed.breaker.state is BreakerState.OPEN
    assert feed.last_error == "HTTP 503"

    # 探测再失败：仍是 OPEN，但不再重复报告「刚打开」，冷却加倍
    feed.begin_attempt()
    assert feed.record_failure(T0, "HTTP 503") is False
    assert feed.next_run_at == T0 + timedelta(hours=1)

    # 探测成功：恢复正常
    feed.begin_attempt()
    feed.record_success(T0, "hash")
    assert feed.breaker == CircuitBreaker()
    assert feed.last_error is None
    assert feed.next_run_at == T0 + timedelta(minutes=5)
