"""出站 HTTP 的 httpx 实现：限速、超时、重试，并把失败翻译成领域错误。

这里是「装饰器」思路的集中体现：适配器只调用 `get()`，
限速与重试这些横切关注点不出现在任何一个适配器里。
"""

import asyncio
import random
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager

import httpx

from buzzhive.ingestion.application.ports import HttpClient, HttpResponse
from buzzhive.ingestion.domain.errors import SourceRejected, SourceUnavailable
from buzzhive.ingestion.domain.ratelimit import TokenBucket

_RETRY_BASE_SECONDS = 1.0
_RETRY_CAP_SECONDS = 30.0


class HttpxClient:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout_seconds: float = 15.0,
        max_attempts: int = 3,
        rate_per_second: float = 2.0,
        burst: int = 10,
        host_intervals: Mapping[str, float] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            http2=transport is None,
            transport=transport,
            follow_redirects=True,
            timeout=httpx.Timeout(timeout_seconds),
            headers={"User-Agent": user_agent, "Accept": "*/*"},
        )
        self._max_attempts = max_attempts
        self._rate = rate_per_second
        self._burst = float(burst)
        # 多个榜单共用同一主机时，可以单独收紧限速，禁止突发请求。
        self._buckets = {
            host: TokenBucket(rate=min(self._rate, 1 / seconds), capacity=1)
            for host, seconds in (host_intervals or {}).items()
        }
        self._sleep = sleep
        self._monotonic = monotonic
        self._rng = rng or random.Random()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        host = httpx.URL(url).host
        last_error = ""
        for attempt in range(1, self._max_attempts + 1):
            await self._throttle(host)
            retry_after: float | None = None
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.TransportError as exc:  # 连接失败、超时、协议错误
                last_error = f"{type(exc).__name__}: {exc}".rstrip(": ")
            else:
                status = response.status_code
                if status < 400:
                    return HttpResponse(
                        url=str(response.url),
                        status=status,
                        content_type=response.headers.get("content-type", ""),
                        text=response.text,
                    )
                if status != 429 and status < 500:
                    raise SourceRejected(f"HTTP {status}：{url}")
                last_error = f"HTTP {status}"
                retry_after = _parse_retry_after(response.headers.get("retry-after"))

            if attempt < self._max_attempts:
                await self._sleep(self._backoff(attempt, retry_after))

        raise SourceUnavailable(f"{last_error}（共尝试 {self._max_attempts} 次）：{url}")

    async def _throttle(self, host: str) -> None:
        bucket = self._buckets.get(host)
        if bucket is None:
            bucket = self._buckets[host] = TokenBucket(rate=self._rate, capacity=self._burst)
        wait = bucket.reserve(self._monotonic())
        if wait > 0:
            await self._sleep(wait)

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        """指数退避加抖动；对方给了 Retry-After 就以它为下限。"""
        delay = min(_RETRY_CAP_SECONDS, _RETRY_BASE_SECONDS * 2 ** (attempt - 1))
        delay *= self._rng.uniform(0.5, 1.0)
        if retry_after is not None:
            delay = max(delay, min(retry_after, _RETRY_CAP_SECONDS))
        return delay


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP 日期形式的 Retry-After 很少见，忽略


class LiveHttpGateway:
    """直接访问真实数据源。所有 Feed 共用一个客户端，限速状态因此是全局的。"""

    def __init__(self, client: HttpClient) -> None:
        self._client = client

    @asynccontextmanager
    async def session(self, feed_slug: str) -> AsyncGenerator[HttpClient]:
        yield self._client
