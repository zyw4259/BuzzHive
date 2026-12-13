"""适配器支撑代码的测试：解析工具、声明式 JSON 适配器、目录加载、录像键、HTTP 客户端。"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from buzzhive.ingestion.adapters.catalog import CatalogError, YamlCatalog, parse_interval
from buzzhive.ingestion.adapters.http.cassette import request_key
from buzzhive.ingestion.adapters.http.httpx_client import HttpxClient
from buzzhive.ingestion.adapters.sources import _parsing as parsing
from buzzhive.ingestion.adapters.sources.finance_flash import headline
from buzzhive.ingestion.adapters.sources.json_api import JsonApiAdapter
from buzzhive.ingestion.adapters.sources.registry import builtin_registry
from buzzhive.ingestion.adapters.sources.rss import RssAdapter
from buzzhive.ingestion.application.ports import HttpResponse
from buzzhive.ingestion.domain.entry import RawEntry
from buzzhive.ingestion.domain.errors import ParseDrift, SourceRejected, SourceUnavailable

# ---------------------------------------------------------------- 解析工具


def test_dig_walks_dicts_and_lists() -> None:
    data = {"data": {"list": [{"title": "a"}, {"title": "b"}]}}
    assert parsing.dig(data, "data.list.1.title") == "b"
    assert parsing.dig(data, "") is data
    assert parsing.dig_opt(data, "data.missing.x") is None
    with pytest.raises(KeyError):
        parsing.dig(data, "data.list.5.title")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1234, 1234.0),
        ("36,280", 36280.0),
        ("3.3w", 33000.0),
        ("1173 万热度", 11_730_000.0),
        ("1.2亿", 120_000_000.0),
        ("469 stars today", 469.0),
        ("", None),
        (None, None),
        (True, None),
    ],
)
def test_to_float(raw: object, expected: float | None) -> None:
    assert parsing.to_float(raw) == expected


def test_parse_records_tolerates_few_bad_records_but_detects_drift() -> None:
    def build(record: dict[str, str]) -> RawEntry | None:
        if record.get("ad"):
            return None  # 有意过滤
        return RawEntry(external_id=record["id"], title=record["title"], url=record["url"])

    good = [{"id": str(i), "title": "t", "url": "https://x.test/"} for i in range(9)]
    entries = parsing.parse_records([*good, {"id": "bad"}, {"ad": "1"}], build)
    assert len(entries) == 9  # 1 条坏数据（10%）被容忍，广告位不计入

    with pytest.raises(ParseDrift):
        parsing.parse_records([*good[:2], {"id": "bad"}, {"id": "bad2"}], build)


def test_headline_prefers_bracket_title() -> None:
    assert headline("【央行开展逆回购操作】央行今日开展……") == "央行开展逆回购操作"
    assert headline("美联储官员表示通胀仍然偏高。") == "美联储官员表示通胀仍然偏高。"
    assert len(headline("长" * 200)) == 60


# ---------------------------------------------------------------- 声明式 JSON 适配器


class StubHttp:
    def __init__(self, body: str) -> None:
        self.body = body
        self.calls: list[tuple[str, Mapping[str, str] | None, Mapping[str, str] | None]] = []

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        self.calls.append((url, params, headers))
        return HttpResponse(url=url, status=200, content_type="application/json", text=self.body)


async def test_rss_distinguishes_empty_feed_from_error_page_and_honours_limit() -> None:
    config = {"url": "https://example.com/top.rss", "limit": 1}
    rss = '<rss version="2.0"><channel><title>日榜</title>{}</channel></rss>'
    adapter = RssAdapter()
    assert await adapter.fetch(config, StubHttp(rss.format(""))) == []
    with pytest.raises(ParseDrift):
        await adapter.fetch(config, StubHttp("<html><body>请稍候</body></html>"))
    items = "".join(
        f"<item><title>{i}</title><link>https://example.com/{i}</link></item>" for i in range(2)
    )
    entries = await adapter.fetch(config, StubHttp(rss.format(items)))
    assert [entry.title for entry in entries] == ["0"]


JSON_CONFIG = {
    "url": "https://api.example.com/hot",
    "params": {"page": 0},
    "items": "data.list",
    "fields": {
        "external_id": "id",
        "title": "info.title",
        "url": {"template": "https://example.com/s?q={info.title|quote}&id={id}"},
        "heat": "stat.view",
        "author": "owner.name",
        "published_at": {"path": "ts", "format": "epoch_s"},
    },
    "extra": {"likes": "stat.like", "missing": "stat.nope"},
}


async def test_json_adapter_maps_fields_templates_and_formats() -> None:
    http = StubHttp(
        """{"data": {"list": [
            {"id": 7, "info": {"title": " 热点 A "}, "stat": {"view": "1.5万", "like": 3},
             "owner": {"name": "作者"}, "ts": 1796990700},
            {"id": 8, "info": {"title": "热点 B"}, "stat": {}}
        ]}}"""
    )
    entries = await JsonApiAdapter().fetch(JSON_CONFIG, http)

    assert http.calls == [("https://api.example.com/hot", {"page": "0"}, None)]
    first, second = entries
    assert first.external_id == "7"
    assert first.title == "热点 A"
    assert first.url == "https://example.com/s?q=%20%E7%83%AD%E7%82%B9%20A%20&id=7"
    assert first.heat == 15000.0
    assert first.author == "作者"
    assert first.published_at == datetime(2026, 12, 11, 12, 5, tzinfo=UTC)
    assert first.extra == {"likes": 3}  # 取不到的 extra 字段直接省略
    assert second.heat is None
    assert second.published_at is None


async def test_json_adapter_raises_drift_when_list_path_is_wrong() -> None:
    with pytest.raises(ParseDrift):
        await JsonApiAdapter().fetch(JSON_CONFIG, StubHttp('{"data": {"items": []}}'))
    with pytest.raises(ParseDrift):
        await JsonApiAdapter().fetch(JSON_CONFIG, StubHttp("<html>blocked</html>"))


# ---------------------------------------------------------------- 目录


def test_builtin_catalog_is_valid_and_all_adapters_exist() -> None:
    catalog = YamlCatalog.builtin()
    feeds = [feed for source in catalog.sources() for feed in source.feeds]
    assert len(feeds) >= 10
    assert {source.category for source in catalog.sources()} == {"tech", "finance", "general"}
    assert catalog.adapter_names() <= set(builtin_registry().names())


def test_parse_interval() -> None:
    assert parse_interval("90s") == timedelta(seconds=90)
    assert parse_interval("10m") == timedelta(minutes=10)
    assert parse_interval("6h") == timedelta(hours=6)
    with pytest.raises(CatalogError):
        parse_interval("soon")


@pytest.mark.parametrize(
    "text",
    [
        "feeds: []",
        "sources:\n  - {slug: Bad_Slug, name: x, category: t, homepage: 'https://x.t', feeds: []}",
        """sources:
  - slug: a
    name: A
    category: tech
    homepage: https://a.test
    feeds:
      - {slug: dup, name: n, kind: ranking, item_type: post, adapter: json, interval: 5m}
      - {slug: dup, name: n, kind: ranking, item_type: post, adapter: json, interval: 5m}
""",
        """sources:
  - slug: a
    name: A
    category: tech
    homepage: https://a.test
    feeds:
      - {slug: f, name: n, kind: weekly, item_type: post, adapter: json, interval: 5m}
""",
    ],
)
def test_catalog_rejects_invalid_definitions(text: str) -> None:
    with pytest.raises(CatalogError):
        YamlCatalog.from_text(text)


def test_request_key_is_stable_regardless_of_param_order() -> None:
    a = request_key("https://x.test/api?b=2", {"a": "1", "c": ""})
    b = request_key("https://x.test/api?c=&a=1", {"b": "2"})
    assert a == b == "https://x.test/api?a=1&b=2&c="


# ---------------------------------------------------------------- HTTP 客户端


def make_client(handler: httpx.MockTransport, **kwargs: object) -> tuple[HttpxClient, list[float]]:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = HttpxClient(
        user_agent="BuzzHive-Test/0",
        transport=handler,
        sleep=fake_sleep,
        monotonic=lambda: 0.0,
        **kwargs,  # pyright: ignore[reportArgumentType]
    )
    return client, sleeps


async def test_http_client_sends_identity_and_returns_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["user-agent"] == "BuzzHive-Test/0"
        assert request.url.params["q"] == "1"
        return httpx.Response(200, json={"ok": True})

    client, _ = make_client(httpx.MockTransport(handler))
    response = await client.get("https://x.test/api", params={"q": "1"})
    assert response.status == 200
    assert response.json() == {"ok": True}
    await client.aclose()


async def test_http_client_retries_transient_errors_then_succeeds() -> None:
    statuses = iter([503, 429, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(next(statuses), text="ok")

    client, sleeps = make_client(httpx.MockTransport(handler), max_attempts=3)
    assert (await client.get("https://x.test/")).text == "ok"
    assert len(sleeps) == 2  # 两次退避
    assert 0.5 <= sleeps[0] <= 1.0
    assert 1.0 <= sleeps[1] <= 2.0  # 指数增长，带抖动
    await client.aclose()


async def test_http_client_gives_up_after_max_attempts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    client, sleeps = make_client(httpx.MockTransport(handler), max_attempts=3)
    with pytest.raises(SourceUnavailable, match="共尝试 3 次"):
        await client.get("https://x.test/")
    assert len(sleeps) == 2
    await client.aclose()


async def test_http_client_does_not_retry_rejections() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403)

    client, sleeps = make_client(httpx.MockTransport(handler))
    with pytest.raises(SourceRejected, match="HTTP 403"):
        await client.get("https://x.test/")
    assert calls == 1
    assert sleeps == []
    await client.aclose()


async def test_http_client_honours_retry_after() -> None:
    statuses = iter([429, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        return httpx.Response(status, headers={"Retry-After": "7"} if status == 429 else {})

    client, sleeps = make_client(httpx.MockTransport(handler))
    await client.get("https://x.test/")
    assert sleeps == [7.0]
    await client.aclose()


async def test_http_client_throttles_per_host() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    client, sleeps = make_client(httpx.MockTransport(handler), rate_per_second=2.0, burst=2)
    for _ in range(4):
        await client.get("https://a.test/")
    await client.get("https://b.test/")  # 另一个主机有自己的令牌桶，不受影响
    assert sleeps == [0.5, 1.0]
    await client.aclose()


async def test_host_interval_prevents_bursts_only_for_that_host() -> None:
    client, sleeps = make_client(
        httpx.MockTransport(lambda request: httpx.Response(200)), host_intervals={"linux.do": 5.0}
    )
    for _ in range(3):
        await client.get("https://linux.do/top.rss")
        await client.get("https://a.test/")
    assert sleeps == [5.0, 10.0]
    await client.aclose()
