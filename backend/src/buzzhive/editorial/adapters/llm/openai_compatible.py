"""模型网关的 OpenAI 兼容实现：POST {base_url}/chat/completions，流式。

DeepSeek、通义千问、豆包、Kimi、智谱和各种中转站都是这个协议，换一家只改三个环境变量。
用 httpx 直接实现：只用到这一个接口，自己写才能把超时、重试和参数协商讲清楚。

三件事值得说明（设计文档 6.5 节「模型网关」）：
- 参数协商：各家对可选参数的支持不一样。先带上全部参数；对方返回 400 并点名某个参数时，
  去掉或改写它再试，并记住结果。
- 重试：连接失败、超时、429、5xx 按指数退避重试，遵守 Retry-After；
  密钥无效、模型名不对这类错误重试没有意义，直接报出来。
- 超时分两段：相邻两段数据之间的间隔、整次调用的总时长。
"""

import asyncio
import json
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from buzzhive.editorial.application.ports import ChatMessage, Completion
from buzzhive.editorial.domain.errors import ModelRejected, ModelUnavailable

log = logging.getLogger(__name__)

_RETRY_BASE_SECONDS = 2.0
_RETRY_CAP_SECONDS = 30.0
_MAX_NEGOTIATIONS = 4


class OpenAICompatibleModel:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.4,
        idle_timeout: float = 90.0,
        total_timeout: float = 300.0,
        max_attempts: int = 3,
        extra_headers: Mapping[str, str] | None = None,
        reasoning_effort: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(connect=15.0, read=idle_timeout, write=30.0, pool=15.0),
            # 附加请求头放在前面：它可以换掉 User-Agent 之类，但换不掉认证头
            headers={
                **(extra_headers or {}),
                "Authorization": f"Bearer {api_key}",
                "Accept": "text/event-stream",
            },
        )
        self._total_timeout = total_timeout
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._rng = rng or random.Random()
        # 可选参数。对方不认哪个，就从这里去掉，同一进程里不再重复试探。
        self._optional: dict[str, Any] = {
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "stream_options": {"include_usage": True},
        }
        if reasoning_effort:
            self._optional["reasoning_effort"] = reasoning_effort
        # 输出长度上限的参数名：多数服务叫 max_tokens，有的模型只认 max_completion_tokens
        self._token_param: str | None = "max_tokens"

    @property
    def name(self) -> str:
        return self._model

    async def aclose(self) -> None:
        await self._client.aclose()

    async def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int,
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        started = time.monotonic()
        attempt = 0
        negotiations = 0
        while True:
            attempt += 1
            retry_after: float | None = None
            try:
                async with asyncio.timeout(self._total_timeout):
                    reply = await self._once(messages, max_tokens, on_text)
            except _BadRequest as exc:
                # 对方点名了某个参数：调整后重试，不算一次失败
                if negotiations < _MAX_NEGOTIATIONS and self._adapt(exc.detail):
                    negotiations += 1
                    attempt -= 1
                    continue
                raise ModelRejected(f"请求被拒绝（HTTP 400）：{exc.detail}") from exc
            except _Retryable as exc:
                error = str(exc)
                retry_after = exc.retry_after
            except TimeoutError:
                error = f"超过 {self._total_timeout:.0f} 秒没有完成"
            except httpx.TimeoutException:
                error = "等待模型响应超时"
            except httpx.TransportError as exc:
                error = f"连不上模型服务（{type(exc).__name__}）"
            else:
                return Completion(
                    text=reply.text,
                    prompt_tokens=reply.prompt_tokens,
                    completion_tokens=reply.completion_tokens,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    truncated=reply.finish_reason == "length",
                )

            if attempt >= self._max_attempts:
                raise ModelUnavailable(f"{error}，共尝试 {attempt} 次")
            log.warning("模型调用失败，准备重试（第 %d 次）：%s", attempt, error)
            await self._sleep(self._backoff(attempt, retry_after))

    async def _once(
        self,
        messages: Sequence[ChatMessage],
        max_tokens: int,
        on_text: Callable[[str], None] | None,
    ) -> _Reply:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            **self._optional,
        }
        if self._token_param is not None:
            body[self._token_param] = max_tokens

        async with self._client.stream("POST", self._url, json=body) as response:
            status = response.status_code
            if status >= 400:
                detail = _error_detail(await response.aread())
                if status == 400:
                    raise _BadRequest(detail)
                if status in (401, 403):
                    raise ModelRejected(f"密钥无效或没有权限（HTTP {status}）：{detail}")
                if status == 404:
                    raise ModelRejected(f"接口地址或模型名不对（HTTP 404）：{detail}")
                if status == 429 or status >= 500:
                    raise _Retryable(
                        f"HTTP {status}：{detail}",
                        _parse_retry_after(response.headers.get("retry-after")),
                    )
                raise ModelRejected(f"HTTP {status}：{detail}")

            if "text/event-stream" not in response.headers.get("content-type", ""):
                # 有的中转不支持流式，一次把整段结果返回
                reply = _whole(await response.aread())
                if on_text is not None and reply.text:
                    on_text(reply.text)
            else:
                reply = await _stream(response, on_text)

        if not reply.text.strip():
            raise _Retryable("模型没有返回任何内容", None)
        return reply

    def _adapt(self, detail: str) -> bool:
        """按 400 的错误信息调整参数。调整了返回 True；看不出是哪个参数的问题返回 False。"""
        lowered = detail.lower()
        if "max_tokens" in lowered and self._token_param == "max_tokens":
            # 提到了新名字就换成新名字；否则是数值超出了对方的上限，干脆不传，用对方的默认值
            self._token_param = (
                "max_completion_tokens" if "max_completion_tokens" in lowered else None
            )
            log.info("模型服务不接受 max_tokens，改为 %s", self._token_param or "不传")
            return True
        for name in ("response_format", "stream_options", "temperature", "reasoning_effort"):
            if name in lowered and name in self._optional:
                del self._optional[name]
                log.info("模型服务不接受 %s，已去掉", name)
                return True
        return False

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        """指数退避加抖动；对方给了 Retry-After 就以它为下限。"""
        delay = min(_RETRY_CAP_SECONDS, _RETRY_BASE_SECONDS * 2 ** (attempt - 1))
        delay *= self._rng.uniform(0.5, 1.0)
        if retry_after is not None:
            delay = max(delay, min(retry_after, _RETRY_CAP_SECONDS))
        return delay


# ---------------------------------------------------------------- 响应解析


@dataclass(slots=True)
class _Reply:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    finish_reason: str | None


class _BadRequest(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class _Retryable(Exception):
    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


async def _stream(response: httpx.Response, on_text: Callable[[str], None] | None) -> _Reply:
    """读 SSE 流：每行一个 `data: {...}`，以 `data: [DONE]` 结束。"""
    reply = _Reply(text="", prompt_tokens=None, completion_tokens=None, finish_reason=None)
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except ValueError:
            continue
        if not isinstance(chunk, dict):
            continue
        if "error" in chunk:
            raise _Retryable(f"模型服务中途报错：{_error_detail(data.encode())}", None)
        _read_usage(chunk, reply)
        for choice in chunk.get("choices") or []:
            # 会先思考再作答的模型把思考过程放在 reasoning_content 里，这里只取正文
            piece = (choice.get("delta") or {}).get("content")
            if isinstance(piece, str) and piece:
                reply.text += piece
                if on_text is not None:
                    on_text(reply.text)
            reply.finish_reason = choice.get("finish_reason") or reply.finish_reason
    return reply


def _whole(raw: bytes) -> _Reply:
    """解析非流式的响应。"""
    reply = _Reply(text="", prompt_tokens=None, completion_tokens=None, finish_reason=None)
    try:
        payload = json.loads(raw)
    except ValueError:
        return reply
    if not isinstance(payload, dict):
        return reply
    _read_usage(payload, reply)
    for choice in payload.get("choices") or []:
        content = (choice.get("message") or {}).get("content")
        if isinstance(content, str):
            reply.text += content
        reply.finish_reason = choice.get("finish_reason") or reply.finish_reason
    return reply


def _read_usage(payload: dict[str, Any], reply: _Reply) -> None:
    usage = payload.get("usage")
    if isinstance(usage, dict):
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if isinstance(prompt, int):
            reply.prompt_tokens = prompt
        if isinstance(completion, int):
            reply.completion_tokens = completion


def _error_detail(raw: bytes) -> str:
    """从错误响应里取出给人看的那句话。各家的格式大同小异：{"error": {"message": ...}}。

    这句话会写进日志、进度和报告里，所以要整理成一行：中转站常把上游的整张错误网页
    原样塞进 message，这时只留网页的标题，并带上它给的错误代码。
    """
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(text)
    except ValueError:
        return _one_line(text) or "没有错误信息"
    if isinstance(payload, dict):
        error = payload.get("error", payload)
        if isinstance(error, dict):
            message = error.get("message") or error.get("msg")
            code = error.get("code")
            if isinstance(message, str) and message:
                line = _one_line(message)
                if isinstance(code, str) and code and code not in line:
                    return f"{code}（{line}）" if line else code
                return line or "没有错误信息"
            if isinstance(code, str) and code:
                return code
        if isinstance(error, str) and error:
            return _one_line(error)
    return _one_line(text)


_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")


def _one_line(text: str, limit: int = 160) -> str:
    """整理成一行给人看的话：是网页就取它的标题，去掉标签和多余的空白，太长则截断。"""
    if "<" in text and ">" in text:
        title = _TITLE.search(text)
        text = title.group(1) if title else _TAG.sub(" ", text)
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
