"""模型网关（OpenAI 兼容的 /chat/completions）的测试：流式解析、参数协商、重试与错误分类。

用 httpx.MockTransport 扮演模型服务；退避等待换成只记下时长的假 sleep，
测试不真的等待，也不访问网络。
对应设计文档 6.5 节「模型网关」。
"""

import asyncio
import json
import random
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from buzzhive.editorial.adapters.llm.openai_compatible import OpenAICompatibleModel
from buzzhive.editorial.adapters.llm.unconfigured import UnconfiguredModel
from buzzhive.editorial.application.ports import ChatMessage
from buzzhive.editorial.domain.errors import ModelNotConfigured, ModelRejected, ModelUnavailable

BASE = "https://llm.test/v1"
MESSAGES = [ChatMessage("system", "只输出 JSON"), ChatMessage("user", "材料")]


class FakeService:
    """按顺序给出预设的响应（或抛出预设的传输错误），并记下收到的每个请求。"""

    def __init__(self, *replies: httpx.Response | Exception) -> None:
        self._replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


def sse(*chunks: dict[str, Any] | str) -> httpx.Response:
    """一个流式响应。字符串原样放在 data: 后面（如 [DONE]），字典转成 JSON。"""
    lines = [": keep-alive\n\n", "event: ping\n\n"]  # 注释与别的事件行都应被忽略
    for chunk in chunks:
        data = chunk if isinstance(chunk, str) else json.dumps(chunk, ensure_ascii=False)
        lines.append(f"data: {data}\n\n")
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream; charset=utf-8"},
        content="".join(lines).encode(),
    )


def delta(
    text: str | None = None, *, reasoning: str | None = None, finish: str | None = None
) -> dict[str, Any]:
    piece: dict[str, Any] = {}
    if text is not None:
        piece["content"] = text
    if reasoning is not None:
        piece["reasoning_content"] = reasoning
    return {"choices": [{"index": 0, "delta": piece, "finish_reason": finish}]}


def ok(text: str = '{"ok": true}') -> httpx.Response:
    return sse(delta(text, finish="stop"), "[DONE]")


def failure(status: int, message: str, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, headers=headers, json={"error": {"message": message}})


@asynccontextmanager
async def gateway(
    service: Any, *, base_url: str = BASE, max_attempts: int = 3, total_timeout: float = 300.0
) -> AsyncGenerator[tuple[OpenAICompatibleModel, list[float]]]:
    delays: list[float] = []

    async def sleep(seconds: float) -> None:
        delays.append(seconds)

    model = OpenAICompatibleModel(
        base_url=base_url,
        api_key="sk-test",
        model="test-model",
        max_attempts=max_attempts,
        total_timeout=total_timeout,
        transport=httpx.MockTransport(service),
        sleep=sleep,
        rng=random.Random(7),
    )
    try:
        yield model, delays
    finally:
        await model.aclose()


# ---------------------------------------------------------------- 正常作答


@pytest.mark.parametrize("base_url", ["https://llm.test/v1", "https://llm.test/v1/"])
async def test_streaming_answer_is_assembled_from_deltas(base_url: str) -> None:
    service = FakeService(
        sse(
            delta(reasoning="先想一想该怎么写"),  # 先思考再作答的模型：思考过程不算正文
            delta('{"headline": '),
            delta(""),
            delta('"标题"}', finish="stop"),
            "这一行不是 JSON",
            {"choices": [], "usage": {"prompt_tokens": 321, "completion_tokens": 45}},
            "[DONE]",
        )
    )
    seen: list[str] = []

    async with gateway(service, base_url=base_url) as (model, delays):
        completion = await model.complete(MESSAGES, max_tokens=900, on_text=seen.append)

    assert completion.text == '{"headline": "标题"}'
    assert (completion.prompt_tokens, completion.completion_tokens) == (321, 45)
    assert completion.truncated is False
    assert completion.duration_ms >= 0
    assert seen == ['{"headline": ', '{"headline": "标题"}']  # 每次回调都是到目前为止的全文
    assert delays == []
    assert model.name == "test-model"

    [request] = service.requests
    assert request.method == "POST"
    assert str(request.url) == "https://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test"
    [body] = service.bodies
    assert body["model"] == "test-model"
    assert body["stream"] is True
    assert body["max_tokens"] == 900
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"] == [
        {"role": "system", "content": "只输出 JSON"},
        {"role": "user", "content": "材料"},
    ]


async def test_a_non_streaming_json_response_is_accepted() -> None:
    service = FakeService(
        httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            },
        )
    )
    seen: list[str] = []

    async with gateway(service) as (model, _):
        completion = await model.complete(MESSAGES, max_tokens=500, on_text=seen.append)

    assert (completion.text, completion.prompt_tokens, completion.completion_tokens) == (
        '{"a": 1}',
        10,
        3,
    )
    assert seen == ['{"a": 1}']


async def test_hitting_the_length_limit_marks_the_answer_truncated() -> None:
    service = FakeService(sse(delta('{"headline": "写到一半'), delta(finish="length"), "[DONE]"))

    async with gateway(service) as (model, _):
        completion = await model.complete(MESSAGES, max_tokens=50)

    assert completion.truncated is True
    assert completion.prompt_tokens is None  # 对方没报用量


# ---------------------------------------------------------------- 参数协商


async def test_max_tokens_is_renamed_when_the_service_asks_and_it_is_remembered() -> None:
    service = FakeService(
        failure(
            400,
            "Unsupported parameter: 'max_tokens' is not supported with this model. "
            "Use 'max_completion_tokens' instead.",
        ),
        ok(),
        ok(),
    )

    async with gateway(service) as (model, delays):
        await model.complete(MESSAGES, max_tokens=900)
        await model.complete(MESSAGES, max_tokens=800)

    first, retried, later = service.bodies
    assert first["max_tokens"] == 900
    assert "max_completion_tokens" not in first
    assert retried["max_completion_tokens"] == 900
    assert "max_tokens" not in retried
    # 同一进程里记住了结果，不再重复试探
    assert later["max_completion_tokens"] == 800
    assert "max_tokens" not in later
    assert delays == []  # 协商不算失败，不退避


async def test_an_out_of_range_max_tokens_is_dropped() -> None:
    service = FakeService(failure(400, "max_tokens must be less than or equal to 4096"), ok())

    async with gateway(service) as (model, _):
        await model.complete(MESSAGES, max_tokens=9000)

    assert "max_tokens" not in service.bodies[1]
    assert "max_completion_tokens" not in service.bodies[1]


@pytest.mark.parametrize(
    ("message", "parameter"),
    [
        ("response_format is not supported by this model", "response_format"),
        ("Unsupported value: 'temperature' does not support 0.4", "temperature"),
        ("stream_options: unknown field", "stream_options"),
    ],
)
async def test_an_unsupported_optional_parameter_is_dropped_and_remembered(
    message: str, parameter: str
) -> None:
    service = FakeService(failure(400, message), ok(), ok())

    async with gateway(service) as (model, _):
        await model.complete(MESSAGES, max_tokens=900)
        await model.complete(MESSAGES, max_tokens=900)

    first, retried, later = service.bodies
    assert parameter in first
    assert parameter not in retried
    assert parameter not in later
    assert retried["max_tokens"] == 900  # 其余参数不受影响


async def test_a_bad_request_that_names_no_known_parameter_is_rejected() -> None:
    service = FakeService(failure(400, "messages: content must not be empty"))

    async with gateway(service) as (model, delays):
        with pytest.raises(ModelRejected, match="content must not be empty"):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(service.requests) == 1
    assert delays == []


async def test_the_same_parameter_is_not_negotiated_forever() -> None:
    complaint = "response_format is not supported by this model"
    service = FakeService(failure(400, complaint), failure(400, complaint))

    async with gateway(service) as (model, _):
        with pytest.raises(ModelRejected):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(service.requests) == 2


# ---------------------------------------------------------------- 错误分类与重试


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_configuration_errors_are_not_retried(status: int) -> None:
    service = FakeService(failure(status, "invalid api key or model"))

    async with gateway(service) as (model, delays):
        with pytest.raises(ModelRejected, match="invalid api key or model"):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(service.requests) == 1
    assert delays == []


async def test_rate_limits_are_retried_honouring_retry_after_then_give_up() -> None:
    service = FakeService(
        *(failure(429, "slow down", headers={"retry-after": "7"}) for _ in range(3))
    )

    async with gateway(service) as (model, delays):
        with pytest.raises(ModelUnavailable, match="共尝试 3 次"):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(service.requests) == 3
    assert delays == [7.0, 7.0]  # 两次重试之间各等一次，以 Retry-After 为下限


async def test_an_error_page_from_a_relay_is_reported_as_one_clean_line() -> None:
    """中转站常把上游的整张错误网页塞进 message。这句话会写进报告，所以只留错误代码和网页标题。"""
    page = (
        "<html>\r\n<head><title>401 Authorization Required</title></head>\r\n<body>\r\n"
        "<center><h1>401 Authorization Required</h1></center>\r\n<hr><center>openresty</center>"
        "\r\n</body>\r\n</html>"
    )
    wrapped = httpx.Response(503, json={"error": {"code": "no_healthy_account", "message": page}})
    service = FakeService(wrapped, wrapped, httpx.Response(502, text=page))

    async with gateway(service) as (model, _):
        with pytest.raises(ModelUnavailable) as raised:
            await model.complete(MESSAGES, max_tokens=900)

    message = str(raised.value)
    assert "HTTP 502：401 Authorization Required" in message  # 最后一次的原因，网页只留标题
    assert "<" not in message
    assert "\n" not in message

    relayed = FakeService(wrapped)
    async with gateway(relayed, max_attempts=1) as (model, _):
        with pytest.raises(
            ModelUnavailable, match="no_healthy_account（401 Authorization Required）"
        ):
            await model.complete(MESSAGES, max_tokens=900)


async def test_server_errors_back_off_exponentially() -> None:
    service = FakeService(*(failure(503, "busy") for _ in range(3)))

    async with gateway(service) as (model, delays):
        with pytest.raises(ModelUnavailable, match="HTTP 503"):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(service.requests) == 3
    first, second = delays
    assert 1.0 <= first <= 2.0  # 2 秒乘上 0.5 到 1 之间的抖动
    assert 2.0 <= second <= 4.0


async def test_a_server_error_followed_by_success_succeeds() -> None:
    service = FakeService(failure(500, "oops"), ok('{"second": "try"}'))

    async with gateway(service) as (model, delays):
        completion = await model.complete(MESSAGES, max_tokens=900)

    assert completion.text == '{"second": "try"}'
    assert len(delays) == 1


@pytest.mark.parametrize(
    "error", [httpx.ConnectError("connection refused"), httpx.ReadTimeout("idle too long")]
)
async def test_transport_errors_are_retried(error: Exception) -> None:
    service = FakeService(error, ok())

    async with gateway(service) as (model, delays):
        completion = await model.complete(MESSAGES, max_tokens=900)

    assert completion.text == '{"ok": true}'
    assert len(service.requests) == 2
    assert len(delays) == 1


async def test_persistent_connection_failure_becomes_unavailable() -> None:
    service = FakeService(*(httpx.ConnectError("connection refused") for _ in range(2)))

    async with gateway(service, max_attempts=2) as (model, _):
        with pytest.raises(ModelUnavailable, match="ConnectError"):
            await model.complete(MESSAGES, max_tokens=900)


async def test_an_empty_answer_is_retried_then_unavailable() -> None:
    service = FakeService(
        sse(delta(reasoning="只想不说"), delta(finish="stop"), "[DONE]"),
        sse(delta("   ", finish="stop"), "[DONE]"),
        sse("[DONE]"),
    )

    async with gateway(service) as (model, _):
        with pytest.raises(ModelUnavailable, match="没有返回任何内容"):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(service.requests) == 3


async def test_an_error_in_the_middle_of_the_stream_is_retried_from_scratch() -> None:
    service = FakeService(
        sse(delta('{"headline": "第一次'), {"error": {"message": "upstream overloaded"}}),
        ok('{"headline": "第二次"}'),
    )
    seen: list[str] = []

    async with gateway(service) as (model, _):
        completion = await model.complete(MESSAGES, max_tokens=900, on_text=seen.append)

    assert completion.text == '{"headline": "第二次"}'  # 不和第一次的半截拼在一起
    assert seen[-1] == completion.text
    assert len(service.requests) == 2


async def test_a_call_that_takes_too_long_in_total_is_abandoned() -> None:
    async def stalled(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return ok()

    async with gateway(stalled, max_attempts=2, total_timeout=0.05) as (model, delays):
        with pytest.raises(ModelUnavailable, match="没有完成"):
            await model.complete(MESSAGES, max_tokens=900)

    assert len(delays) == 1


async def test_the_unconfigured_model_always_says_so() -> None:
    model = UnconfiguredModel()
    assert model.name == ""
    with pytest.raises(ModelNotConfigured):
        await model.complete(MESSAGES, max_tokens=900)
