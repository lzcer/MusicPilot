from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessageChunk
from langchain_openai import ChatOpenAI
from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError
from pydantic import SecretStr

from musicpilot.core.scrape_progress import current_scrape_progress

_RATE_LIMIT_RETRIES = 3
_SERVICE_UNAVAILABLE_RETRIES = 3
_AI_CONNECT_TIMEOUT_SECONDS = 15.0
_AI_READ_TIMEOUT_SECONDS = 300.0
_AI_WRITE_TIMEOUT_SECONDS = 60.0
_AI_POOL_TIMEOUT_SECONDS = 60.0


def _retry_after(exc: APIStatusError, default: float) -> float:
    value = exc.response.headers.get("retry-after")
    try:
        if value is None:
            seconds = float(exc.response.headers["retry-after-ms"]) / 1000
        else:
            try:
                seconds = float(value)
            except ValueError:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
                seconds = max(0.0, date.timestamp() - time.time())
        return seconds if math.isfinite(seconds) and seconds >= 0 else default
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return default


def _quota_exhausted(exc: RateLimitError) -> bool:
    codes = {"insufficient_quota", "insufficient_balance", "billing_hard_limit_reached"}
    if exc.code in codes or exc.type in codes:
        return True
    message = exc.message.casefold()
    return any(text in message for text in (
        "exceeded your current quota", "insufficient balance", "余额不足", "配额已用尽",
    ))


class AiRequestQueue(AgentMiddleware[AgentState[Any], Any]):
    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._active = 0
        self._waiting: dict[asyncio.Event, str] = {}
        self._cooldowns: dict[str, asyncio.TimerHandle] = {}

    def set_limit(self, limit: int) -> None:
        self._limit = limit
        self._wake_next()

    def _wake_next(self) -> None:
        if self._active >= self._limit:
            return
        for turn, service in self._waiting.items():
            if service not in self._cooldowns:
                turn.set()
                return

    @asynccontextmanager
    async def _slot(self, service: str) -> AsyncIterator[None]:
        turn = asyncio.Event()
        self._waiting[turn] = service
        if service not in self._cooldowns:
            self._wake_next()
        try:
            while True:
                await turn.wait()
                if self._active < self._limit and service not in self._cooldowns:
                    break
                turn.clear()
            self._active += 1
        finally:
            del self._waiting[turn]
            self._wake_next()
        try:
            yield
        finally:
            self._active -= 1
            self._wake_next()

    def _cool_down(self, service: str, seconds: float) -> None:
        loop = asyncio.get_running_loop()
        until = loop.time() + seconds
        previous = self._cooldowns.get(service)
        if previous:
            if previous.when() >= until:
                return
            previous.cancel()
        self._cooldowns[service] = loop.call_at(until, self._resume, service)

    def _resume(self, service: str) -> None:
        del self._cooldowns[service]
        self._wake_next()

    async def awrap_model_call(
        self, request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        service = urlsplit(str(getattr(request.model, "openai_api_base", ""))).netloc.lower()
        rate_retries = 0
        service_retries = 0
        transient_retried = False
        while True:
            async with self._slot(service):
                try:
                    return await handler(request)
                except RateLimitError as exc:
                    if _quota_exhausted(exc):
                        raise ValueError(
                            "AI 服务余额不足或配额已用尽（HTTP 429），请检查账户配额"
                        ) from None
                    delay = _retry_after(exc, min(2 ** (rate_retries + 1), 8))
                    self._cool_down(service, delay)
                    if rate_retries == _RATE_LIMIT_RETRIES:
                        raise ValueError(
                            f"AI 服务频率受限（HTTP 429），已重试 {rate_retries} 次，请稍后再试"
                        ) from None
                    rate_retries += 1
                    continue
                except APIStatusError as exc:
                    retry = exc.response.headers.get("x-should-retry")
                    if exc.status_code == 503 and retry != "false":
                        delay = _retry_after(exc, 2 ** (service_retries + 1))
                        self._cool_down(service, delay)
                        if service_retries >= _SERVICE_UNAVAILABLE_RETRIES:
                            raise ValueError(
                                f"AI 模型请求失败（HTTP 503），服务暂不可用，"
                                f"已重试 {service_retries} 次，请稍后重试"
                            ) from None
                        service_retries += 1
                        continue
                    if transient_retried or retry == "false" or (
                        retry != "true" and exc.status_code not in {408, 409}
                        and exc.status_code < 500
                    ):
                        raise
                    delay = _retry_after(exc, 0.5)
                except APIConnectionError:
                    if transient_retried:
                        raise
                    delay = 0.5
            transient_retried = True
            await asyncio.sleep(delay)


def chat_model(model: str, base_url: str, api_key: SecretStr) -> ChatOpenAI:
    if not model.strip() or not api_key.get_secret_value().strip():
        raise ValueError("请在设置的 AI 标签页配置模型名称和 API Key")
    return ChatOpenAI(
        model=model,
        base_url=base_url,
        api_key=api_key,
        timeout=(
            _AI_CONNECT_TIMEOUT_SECONDS,
            _AI_READ_TIMEOUT_SECONDS,
            _AI_WRITE_TIMEOUT_SECONDS,
            _AI_POOL_TIMEOUT_SECONDS,
        ),
        max_retries=0,
        use_responses_api=False,
    )


def _service_error_category(exc: APIStatusError) -> str:
    body = exc.body
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    message = str(body.get("message") or "").lower() if isinstance(body, dict) else ""
    if any(phrase in message for phrase in (
        "context length", "context window", "too many tokens", "input is too long",
        "prompt is too long", "maximum number of tokens", "上下文长度",
    )):
        return "输入超过模型上下文长度限制"
    for category in (exc.code, exc.type):
        if category in (
            "context_length_exceeded", "max_tokens_exceeded", "model_not_found", "invalid_api_key",
            "invalid_request_error", "insufficient_quota", "unsupported_parameter",
            "invalid_parameter", "server_error", "permission_denied", "content_policy_violation",
        ):
            return str(category)
    return type(exc).__name__


async def invoke(
    agent: Any, payload: dict[str, Any], *, recursion_limit: int = 6,
    report_service_error: bool = False, stream_stage: str = "",
) -> Any:
    inputs = {"messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]}
    config = {"recursion_limit": recursion_limit}
    try:
        progress = current_scrape_progress.get()
        if progress is None or not stream_stage:
            state = await agent.ainvoke(inputs, config=config)
        else:
            progress.set_stage(f"等待 AI 响应（{stream_stage}）")
            state = {}
            async for mode, data in agent.astream(
                inputs, config=config, stream_mode=["messages", "values"],
            ):
                if mode == "values":
                    state = data
                elif isinstance(data[0], AIMessageChunk) and (
                    data[0].content or data[0].tool_call_chunks
                ):
                    progress.stage = f"AI 正在{stream_stage}"
                    progress.ai_chunks += 1
    except APIStatusError as exc:
        if exc.status_code == 503:
            raise ValueError("AI 模型请求失败（HTTP 503），服务暂不可用，请稍后重试") from None
        if report_service_error:
            raise ValueError(
                f"AI 模型请求失败（HTTP {exc.status_code}，{_service_error_category(exc)}）"
            ) from None
        raise ValueError(f"AI 模型请求失败（HTTP {exc.status_code}），请检查模型配置") from None
    except APITimeoutError:
        raise ValueError(
            "AI 请求超时，可能是整批音轨较多或模型处理较慢，请稍后重试"
        ) from None
    except APIConnectionError:
        raise ValueError("无法连接 AI 模型服务，请检查地址和网络") from None
    if "structured_response" not in state:
        raise ValueError("AI 未返回结构化结果，请使用支持工具调用的模型")
    return state["structured_response"]
