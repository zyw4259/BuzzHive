"""录制与回放：把一次抓取的全部 HTTP 往来存成「录像」（cassette）。

三种用途：
- 契约测试：用录下来的真实响应回放，断言各适配器的解析结果；
- 离线开发：没有网络也能跑完整链路；
- 现场演示：不受网络与对方接口波动的影响。
"""

import json
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from buzzhive.ingestion.application.ports import HttpClient, HttpResponse
from buzzhive.ingestion.domain.errors import SourceUnavailable
from buzzhive.shared.clock import Clock


def request_key(url: str, params: Mapping[str, str] | None = None) -> str:
    """把 URL 与查询参数规范成稳定的键（参数排序），录制与回放用同一个函数。"""
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if params:
        query.extend((str(k), str(v)) for k, v in params.items())
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(sorted(query)), ""))


@dataclass(frozen=True, slots=True)
class Interaction:
    request: str  # request_key 的结果
    status: int
    content_type: str
    body: str


@dataclass(slots=True)
class Cassette:
    feed_slug: str
    recorded_at: str
    interactions: list[Interaction] = field(default_factory=list[Interaction])

    def find(self, key: str) -> Interaction | None:
        return next((i for i in self.interactions if i.request == key), None)


class CassetteStore:
    """按 Feed 的 slug 存取录像文件：<目录>/<slug>.json。"""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def path(self, feed_slug: str) -> Path:
        return self._directory / f"{feed_slug}.json"

    def exists(self, feed_slug: str) -> bool:
        return self.path(feed_slug).is_file()

    def load(self, feed_slug: str) -> Cassette:
        path = self.path(feed_slug)
        if not path.is_file():
            raise SourceUnavailable(f"没有 {feed_slug} 的录像：{path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Cassette(
            feed_slug=raw["feed_slug"],
            recorded_at=raw["recorded_at"],
            interactions=[Interaction(**item) for item in raw["interactions"]],
        )

    def save(self, cassette: Cassette) -> Path:
        path = self.path(cassette.feed_slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(asdict(cassette), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        return path


class ReplayHttpClient:
    def __init__(self, cassette: Cassette) -> None:
        self._cassette = cassette

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        key = request_key(url, params)
        interaction = self._cassette.find(key)
        if interaction is None:
            raise SourceUnavailable(f"录像 {self._cassette.feed_slug} 中没有这个请求：{key}")
        return HttpResponse(
            url=key,
            status=interaction.status,
            content_type=interaction.content_type,
            text=interaction.body,
        )


class RecordingHttpClient:
    def __init__(self, inner: HttpClient, cassette: Cassette) -> None:
        self._inner = inner
        self._cassette = cassette

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        response = await self._inner.get(url, params=params, headers=headers)
        self._cassette.interactions.append(
            Interaction(
                request=request_key(url, params),
                status=response.status,
                content_type=response.content_type,
                body=response.text,
            )
        )
        return response


class ReplayHttpGateway:
    """回放模式：每个 Feed 从自己的录像里取响应，完全不访问网络。"""

    def __init__(self, store: CassetteStore) -> None:
        self._store = store

    @asynccontextmanager
    async def session(self, feed_slug: str) -> AsyncGenerator[HttpClient]:
        yield ReplayHttpClient(self._store.load(feed_slug))


class RecordingHttpGateway:
    """录制模式：访问真实数据源，会话正常结束时把往来写成录像。"""

    def __init__(self, live: HttpClient, store: CassetteStore, clock: Clock) -> None:
        self._live = live
        self._store = store
        self._clock = clock

    @asynccontextmanager
    async def session(self, feed_slug: str) -> AsyncGenerator[HttpClient]:
        recorded_at: datetime = self._clock.now()
        cassette = Cassette(feed_slug=feed_slug, recorded_at=recorded_at.isoformat())
        yield RecordingHttpClient(self._live, cassette)
        self._store.save(cassette)  # 抓取中途抛异常则不会走到这里，不留下残缺的录像
