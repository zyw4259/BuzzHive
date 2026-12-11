"""原始条目整理、内容指纹、令牌桶、URL 规范化的测试。"""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from buzzhive.content.domain.normalize import canonicalize_url, clean_text, normalize_entry
from buzzhive.ingestion.domain.entry import RawEntry, content_hash, prepare_entries
from buzzhive.ingestion.domain.ratelimit import TokenBucket
from buzzhive.shared.types import FeedKind


def entry(external_id: str, rank: int | None = None) -> RawEntry:
    return RawEntry(
        external_id=external_id,
        title=f"标题 {external_id}",
        url=f"https://example.com/{external_id}",
        rank=rank,
    )


entry_lists = st.lists(
    st.builds(
        entry,
        st.text(alphabet="abcdefgh", min_size=1, max_size=3),
        st.one_of(st.none(), st.integers(min_value=1, max_value=99)),
    ),
    max_size=30,
)

# ---------------------------------------------------------------- RawEntry


@pytest.mark.parametrize(
    "kwargs",
    [
        {"external_id": " ", "title": "t", "url": "https://x.test/"},
        {"external_id": "1", "title": "  ", "url": "https://x.test/"},
        {"external_id": "1", "title": "t", "url": "javascript:alert(1)"},
        {"external_id": "1", "title": "t", "url": "https://x.test/", "rank": 0},
    ],
)
def test_raw_entry_rejects_invalid_data(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - 只关心被拒绝，不关心具体措辞
        RawEntry(**kwargs)  # pyright: ignore[reportArgumentType]


@given(entry_lists)
def test_prepare_ranking_gives_unique_ids_and_consecutive_ranks(entries: list[RawEntry]) -> None:
    prepared = prepare_entries(entries, FeedKind.RANKING)
    ids = [e.external_id for e in prepared]
    assert len(ids) == len(set(ids))
    assert [e.rank for e in prepared] == list(range(1, len(prepared) + 1))
    # 幂等：整理过的结果再整理一次不变
    assert prepare_entries(prepared, FeedKind.RANKING) == prepared


@given(entry_lists)
def test_prepare_stream_clears_ranks(entries: list[RawEntry]) -> None:
    assert all(e.rank is None for e in prepare_entries(entries, FeedKind.STREAM))


def test_prepare_ranking_respects_adapter_ranks() -> None:
    prepared = prepare_entries([entry("b", 2), entry("a", 1), entry("c", 5)], FeedKind.RANKING)
    assert [(e.external_id, e.rank) for e in prepared] == [("a", 1), ("b", 2), ("c", 3)]


def test_content_hash_is_order_sensitive_only_for_rankings() -> None:
    forward = [entry("a"), entry("b"), entry("c")]
    backward = list(reversed(forward))
    assert content_hash(forward, FeedKind.RANKING) != content_hash(backward, FeedKind.RANKING)
    assert content_hash(forward, FeedKind.STREAM) == content_hash(backward, FeedKind.STREAM)
    assert content_hash(forward, FeedKind.RANKING) != content_hash(forward[:2], FeedKind.RANKING)


# ---------------------------------------------------------------- 令牌桶


def test_token_bucket_allows_burst_then_spaces_requests() -> None:
    bucket = TokenBucket(rate=2.0, capacity=3)
    waits = [bucket.reserve(now=100.0) for _ in range(6)]
    assert waits == [0.0, 0.0, 0.0, 0.5, 1.0, 1.5]  # 先放行 3 个，其余每 0.5 秒一个


def test_token_bucket_refills_over_time() -> None:
    bucket = TokenBucket(rate=1.0, capacity=2)
    assert [bucket.reserve(0.0), bucket.reserve(0.0)] == [0.0, 0.0]
    assert bucket.reserve(0.0) == 1.0
    assert bucket.reserve(10.0) == 0.0  # 等了足够久，桶重新装满（不超过容量）


@given(
    rate=st.floats(min_value=0.5, max_value=20),
    capacity=st.integers(min_value=1, max_value=10),
    gaps=st.lists(st.floats(min_value=0, max_value=2), min_size=1, max_size=50),
)
def test_token_bucket_never_exceeds_rate(rate: float, capacity: int, gaps: list[float]) -> None:
    """任意到达节奏下，实际放行的请求数都不超过「容量 + 速率 × 时间」。"""
    bucket = TokenBucket(rate=rate, capacity=capacity)
    now = 0.0
    send_times: list[float] = []
    for gap in gaps:
        now += gap
        send_times.append(now + bucket.reserve(now))
    send_times.sort()
    start = send_times[0]
    for index, moment in enumerate(send_times):
        allowed = capacity + rate * (moment - start)
        assert index + 1 <= allowed + 1e-6


# ---------------------------------------------------------------- 标准化


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTPS://Example.COM/Path?b=2&a=1#frag", "https://example.com/Path?b=2&a=1"),
        ("https://example.com:443/a", "https://example.com/a"),
        ("http://example.com:8080/a", "http://example.com:8080/a"),
        ("https://example.com", "https://example.com/"),
        (
            "https://example.com/p?utm_source=x&id=7&spm=abc&utm_medium=y",
            "https://example.com/p?id=7",
        ),
        (
            "https://s.weibo.com/weibo?q=%23话题%23",
            "https://s.weibo.com/weibo?q=%23%E8%AF%9D%E9%A2%98%23",
        ),
        ("https://example.com/p?from=home", "https://example.com/p?from=home"),  # 不动有含义的参数
    ],
)
def test_canonicalize_url(raw: str, expected: str) -> None:
    assert canonicalize_url(raw) == expected


def _make_url(host: str, path: str, query: str) -> str:
    return f"https://{host}.example.com/{path}?{query}"


@given(
    st.builds(
        _make_url,
        st.text(alphabet="abcXYZ", min_size=1, max_size=5),
        st.text(alphabet="abc/", max_size=8),
        st.text(alphabet="abc=&_utm", max_size=12),
    )
)
def test_canonicalize_url_is_idempotent(url: str) -> None:
    once = canonicalize_url(url)
    assert canonicalize_url(once) == once


def test_clean_text_keeps_chinese_punctuation_and_drops_invisible_chars() -> None:
    assert (
        clean_text("  标题，带全角：标点​ \n 和  多余空白  ", 100)
        == "标题，带全角：标点 和 多余空白"
    )
    assert clean_text("一二三四五六七八九十", 6) == "一二三四五…"


def test_normalize_entry_drops_excerpt_equal_to_title() -> None:
    draft = normalize_entry(
        external_id=" 42 ",
        title=" 某公司发布新品 ",
        url="https://example.com/a?utm_source=feed",
        rank=3,
        heat=12.0,
        excerpt="某公司发布新品",
        author=None,
        published_at=None,
        extra={},
    )
    assert draft.external_id == "42"
    assert draft.title == "某公司发布新品"
    assert draft.excerpt is None
    assert draft.canonical_url == "https://example.com/a"
