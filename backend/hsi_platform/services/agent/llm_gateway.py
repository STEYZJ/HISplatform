"""外部 Agent 个人模型网关：OpenAI 兼容 /chat/completions 透传与独立走账。

使用个人 API Token（需 agent 权限）鉴权，模型与上游 Key 来自该用户的
UserLLMConfig。支持非流式与 SSE 流式响应，保留 tools/tool_choice 等字段，
每次调用（包括失败与流式结束）都写入 agent_usage_events 并受月度预算约束。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

import httpx
from sqlalchemy.orm import Session

from ...db import get_session_factory
from . import llm_client
from .llm_client import (
    LLMBudgetExceeded,
    LLMConfigError,
    LLMUpstreamError,
    _as_int,
    _header_request_id,
    _openai_url,
    _redact,
    _truncate,
    record_gateway_usage,
    release_gateway_budget,
    reserve_gateway_budget,
)
from .llm_config import PROVIDERS, _validate_base_url, decrypt_api_key, get_config, get_provider

OPERATION_CHAT = "gateway.chat"
OPERATION_STREAM = "gateway.chat.stream"
DEFAULT_TIMEOUT_SECONDS = 120.0
STREAM_READ_TIMEOUT_SECONDS = 600.0
DEFAULT_MAX_OUTPUT_TOKENS = 1024
MAX_OUTPUT_TOKENS = 200_000


class GatewayRequestError(LLMConfigError):
    """外部 Agent 请求格式或能力不支持。"""


@dataclass
class GatewayContext:
    user_id: int
    provider: str
    model: str
    api_style: str
    base_url: str
    api_key: str = field(repr=False)
    price_in: float
    price_out: float
    pricing_known: bool
    currency: str
    reserved_amount: float
    prompt_chars: int
    max_output_tokens: int
    requested_model: str = ""
    upstream_url: str = ""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class StreamState:
    content_chars: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    request_id: str = ""
    status: str = "ok"
    error: str = ""
    estimated: bool = False


def _prepare_gateway(
    session: Session,
    user_id: int | None,
    payload: dict[str, Any],
    *,
    stream: bool,
) -> tuple[GatewayContext, dict[str, Any]]:
    if user_id is None:
        raise LLMConfigError("请启用多用户认证账号以配置个人 API")
    config = get_config(session, int(user_id))
    if config is None or not config.api_key_encrypted:
        raise LLMConfigError("尚未配置个人 LLM API，请先在智能体设置中填写配置")
    if not config.enabled:
        raise LLMConfigError("个人 LLM API 配置已停用，请先启用")
    try:
        api_key = decrypt_api_key(config.api_key_encrypted)
    except ValueError as exc:
        raise LLMConfigError(str(exc)) from exc
    if not api_key:
        raise LLMConfigError("个人 LLM API Key 为空，请重新保存配置")

    preset = get_provider(config.provider) or PROVIDERS["deepseek"]
    api_style = str(preset.get("api_style") or "openai")
    if api_style != "openai":
        label = preset.get("label") or config.provider
        raise GatewayRequestError(
            f"外部 Agent 模型网关仅支持 OpenAI 兼容服务商（当前：{label}）。"
            "可改用 OpenAI 兼容服务商，或让用户自装 Agent 直接使用自己的 API 账号，"
            "只通过平台 MCP 工具操作平台。"
        )
    base_url = (config.base_url or preset.get("default_base_url") or "").strip()
    if not base_url:
        raise LLMConfigError("尚未填写 LLM Base URL，请先完善个人 API 配置")
    try:
        _validate_base_url(base_url)
    except ValueError as exc:
        raise LLMConfigError(str(exc)) from exc

    if not isinstance(payload, dict):
        raise GatewayRequestError("请求体必须是 JSON 对象")
    body = dict(payload)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise GatewayRequestError("请求必须包含非空的 messages 数组")
    requested_model = str(body.get("model") or "").strip()
    # 个人配置的模型是唯一计费口径；忽略外部 Agent 传入的任意模型名。
    body["model"] = config.model

    raw_max_tokens = body.get("max_completion_tokens")
    if raw_max_tokens is None:
        raw_max_tokens = body.get("max_tokens")
    if raw_max_tokens is None:
        max_output_tokens = DEFAULT_MAX_OUTPUT_TOKENS
    else:
        if isinstance(raw_max_tokens, bool):
            raise GatewayRequestError("max_tokens 必须是正整数")
        try:
            max_output_tokens = int(raw_max_tokens)
        except (TypeError, ValueError) as exc:
            raise GatewayRequestError("max_tokens 必须是正整数") from exc
    if max_output_tokens < 1 or max_output_tokens > MAX_OUTPUT_TOKENS:
        raise GatewayRequestError(
            f"max_tokens 必须在 1 到 {MAX_OUTPUT_TOKENS} 之间"
        )

    if stream:
        body["stream"] = True

    prompt_chars = len(
        json.dumps(
            {"messages": messages, "tools": body.get("tools")},
            ensure_ascii=False,
            default=str,
        )
    )
    price_in, price_out, pricing_known = llm_client._resolve_pricing(config)
    reserved = reserve_gateway_budget(
        session,
        user_id=int(user_id),
        config=config,
        prompt_chars=prompt_chars,
        max_output_tokens=max_output_tokens,
    )
    try:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "content-type": "application/json",
            "accept": "text/event-stream" if stream else "application/json",
        }
        ctx = GatewayContext(
            user_id=int(user_id),
            provider=str(config.provider),
            model=str(config.model),
            api_style=api_style,
            base_url=base_url,
            api_key=api_key,
            price_in=float(price_in),
            price_out=float(price_out),
            pricing_known=bool(pricing_known),
            currency=str(config.currency or "CNY"),
            reserved_amount=float(reserved),
            prompt_chars=prompt_chars,
            max_output_tokens=max_output_tokens,
            requested_model=requested_model,
            upstream_url=_openai_url(base_url),
            headers=headers,
        )
    except Exception:
        release_gateway_budget(int(user_id), str(config.currency or "CNY"), float(reserved))
        raise
    return ctx, body


def _usage_from_json(data: dict[str, Any], ctx: GatewayContext) -> tuple[int, int, int, bool]:
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    prompt = _as_int(usage.get("prompt_tokens"))
    completion = _as_int(usage.get("completion_tokens"))
    total = _as_int(usage.get("total_tokens"))
    estimated = False
    if prompt is None:
        prompt = max(1, ctx.prompt_chars // 4)
        estimated = True
    if completion is None:
        completion = 0
        estimated = True
    if total is None:
        total = prompt + completion
        estimated = True
    return max(0, prompt), max(0, completion), max(0, total), estimated


def _completion_chars_from_data(data: dict[str, Any]) -> int:
    chars = 0
    choices = data.get("choices")
    if not isinstance(choices, list):
        return 0
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message")
        if not isinstance(message, dict):
            continue
        for key in ("content", "reasoning_content"):
            value = message.get(key)
            if isinstance(value, str):
                chars += len(value)
        tool_calls = message.get("tool_calls")
        if tool_calls:
            chars += len(json.dumps(tool_calls, ensure_ascii=False, default=str))
    return chars


def _record_ctx_usage(
    session: Session,
    ctx: GatewayContext,
    *,
    operation: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    request_id: str,
    status: str,
    error: str,
    estimated: bool,
    latency_ms: int | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> None:
    meta: dict[str, Any] = {
        "usage_estimated": bool(estimated),
        "requested_model": ctx.requested_model,
    }
    if latency_ms is not None:
        meta["latency_ms"] = int(latency_ms)
    if extra_meta:
        meta.update(extra_meta)
    record_gateway_usage(
        session,
        user_id=ctx.user_id,
        provider=ctx.provider,
        model=ctx.model,
        currency=ctx.currency,
        price_input=ctx.price_in,
        price_output=ctx.price_out,
        pricing_known=ctx.pricing_known,
        operation=operation,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        request_id=request_id[:64],
        status=status,
        error=error,
        meta=meta,
    )


def complete_gateway_chat(
    session: Session,
    user_id: int | None,
    payload: dict[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """非流式代理一次 OpenAI 兼容 chat/completions 请求。"""
    started = time.perf_counter()
    ctx, body = _prepare_gateway(session, user_id, payload, stream=False)
    request_id = ""
    try:
        client_kwargs: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": False,
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        with httpx.Client(**client_kwargs) as client:
            response = client.post(ctx.upstream_url, headers=ctx.headers, json=body)
        request_id = _header_request_id(getattr(response, "headers", None))
        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code >= 400:
            text = ""
            try:
                text = str(response.text or "")
            except Exception:
                text = ""
            raise LLMUpstreamError(
                _truncate(
                    _redact(
                        f"上游 LLM 服务返回 HTTP {status_code}: {text}", ctx.api_key
                    )
                )
            )
        try:
            data = response.json()
        except Exception as exc:
            text = ""
            try:
                text = str(response.text or "")
            except Exception:
                text = ""
            raise LLMUpstreamError(
                _truncate(
                    _redact(
                        f"上游 LLM 响应不是有效 JSON: {text or exc}", ctx.api_key
                    )
                )
            ) from exc
        if not isinstance(data, dict):
            raise LLMUpstreamError("上游 LLM 响应 JSON 不是对象")
        prompt_tokens, completion_tokens, total_tokens, estimated = _usage_from_json(
            data, ctx
        )
        if completion_tokens == 0 and "usage" not in data:
            chars = _completion_chars_from_data(data)
            if chars:
                completion_tokens = max(1, chars // 4)
                total_tokens = prompt_tokens + completion_tokens
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        try:
            _record_ctx_usage(
                session,
                ctx,
                operation=OPERATION_CHAT,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                request_id=request_id or str(data.get("id") or ""),
                status="ok",
                error="",
                estimated=estimated,
                latency_ms=latency_ms,
            )
        finally:
            release_gateway_budget(ctx.user_id, ctx.currency, ctx.reserved_amount)
            ctx.reserved_amount = 0.0
        return data
    except LLMUpstreamError as exc:
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        error_text = _truncate(_redact(str(exc), ctx.api_key))
        try:
            _record_ctx_usage(
                session,
                ctx,
                operation=OPERATION_CHAT,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                request_id=request_id,
                status="failed",
                error=error_text,
                estimated=False,
                latency_ms=latency_ms,
            )
        finally:
            release_gateway_budget(ctx.user_id, ctx.currency, ctx.reserved_amount)
            ctx.reserved_amount = 0.0
        raise LLMUpstreamError(error_text) from exc
    except Exception as exc:
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        error_text = _truncate(
            _redact(f"调用上游 LLM 失败: {type(exc).__name__}: {exc}", ctx.api_key)
        )
        try:
            _record_ctx_usage(
                session,
                ctx,
                operation=OPERATION_CHAT,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                request_id=request_id,
                status="failed",
                error=error_text,
                estimated=False,
                latency_ms=latency_ms,
            )
        finally:
            release_gateway_budget(ctx.user_id, ctx.currency, ctx.reserved_amount)
            ctx.reserved_amount = 0.0
        raise LLMUpstreamError(error_text) from exc


class GatewayStream:
    """一次已打开的流式上游响应；保证最终记账并释放预算。"""

    def __init__(
        self,
        ctx: GatewayContext,
        *,
        body: dict[str, Any],
        client: httpx.Client,
        response: httpx.Response,
        request_id: str,
        started: float,
    ) -> None:
        self.ctx = ctx
        self.body = body
        self.client = client
        self.response = response
        self.state = StreamState(request_id=request_id)
        self.started = started
        self._lock = threading.Lock()
        self._finalized = False

    def _consume_line(self, line: str) -> None:
        if not line.startswith("data:"):
            return
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            return
        try:
            chunk = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(chunk, dict):
            return
        usage = chunk.get("usage")
        if isinstance(usage, dict):
            for key, attr in (
                ("prompt_tokens", "prompt_tokens"),
                ("completion_tokens", "completion_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                value = _as_int(usage.get(key))
                if value is not None:
                    setattr(self.state, attr, value)
        choices = chunk.get("choices")
        if not isinstance(choices, list):
            return
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                delta = choice.get("message")
            if not isinstance(delta, dict):
                continue
            for key in ("content", "reasoning_content"):
                value = delta.get(key)
                if isinstance(value, str):
                    self.state.content_chars += len(value)
            tool_calls = delta.get("tool_calls")
            if tool_calls:
                self.state.content_chars += len(
                    json.dumps(tool_calls, ensure_ascii=False, default=str)
                )

    def iter_bytes(self) -> Iterator[bytes]:
        try:
            for line in self.response.iter_lines():
                yield (line + "\n").encode("utf-8")
                self._consume_line(line)
        except GeneratorExit:
            self.state.status = "failed"
            self.state.error = "客户端提前中断流式响应"
            raise
        except Exception as exc:
            self.state.status = "failed"
            self.state.error = _truncate(
                _redact(f"上游流式响应失败: {type(exc).__name__}: {exc}", self.ctx.api_key)
            )
        finally:
            self.close()

    def close(self) -> None:
        with self._lock:
            if self._finalized:
                return
            self._finalized = True
        try:
            try:
                self.response.close()
            except Exception:
                pass
            try:
                self.client.close()
            except Exception:
                pass
            state = self.state
            prompt = state.prompt_tokens
            completion = state.completion_tokens
            total = state.total_tokens
            estimated = False
            if prompt is None:
                prompt = max(1, self.ctx.prompt_chars // 4)
                estimated = True
            if completion is None:
                completion = (
                    max(1, state.content_chars // 4) if state.content_chars else 0
                )
                estimated = True
            if total is None:
                total = prompt + completion
                estimated = True
            latency_ms = int(round((time.perf_counter() - self.started) * 1000))
            factory = get_session_factory()
            with factory() as session:
                _record_ctx_usage(
                    session,
                    self.ctx,
                    operation=OPERATION_STREAM,
                    prompt_tokens=prompt,
                    completion_tokens=completion,
                    total_tokens=total,
                    request_id=state.request_id,
                    status=state.status,
                    error=_truncate(state.error) if state.error else "",
                    estimated=estimated,
                    latency_ms=latency_ms,
                )
        finally:
            release_gateway_budget(
                self.ctx.user_id, self.ctx.currency, self.ctx.reserved_amount
            )
            self.ctx.reserved_amount = 0.0


def open_gateway_stream(
    session: Session,
    user_id: int | None,
    payload: dict[str, Any],
    *,
    read_timeout: float = STREAM_READ_TIMEOUT_SECONDS,
    transport: httpx.BaseTransport | None = None,
) -> GatewayStream:
    """打开流式上游连接；上游 HTTP 错误会在返回响应前转成 502。"""
    started = time.perf_counter()
    ctx, body = _prepare_gateway(session, user_id, payload, stream=True)
    client_kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(
            connect=15.0, read=max(1.0, float(read_timeout)), write=30.0, pool=30.0
        ),
        "follow_redirects": False,
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    request_id = ""
    try:
        client = httpx.Client(**client_kwargs)
    except Exception as exc:
        release_gateway_budget(ctx.user_id, ctx.currency, ctx.reserved_amount)
        ctx.reserved_amount = 0.0
        error_text = _truncate(
            _redact(f"创建 LLM HTTP 客户端失败: {type(exc).__name__}: {exc}", ctx.api_key)
        )
        raise LLMUpstreamError(error_text) from exc
    try:
        request = client.build_request(
            "POST", ctx.upstream_url, headers=ctx.headers, json=body
        )
        response = client.send(request, stream=True)
        request_id = _header_request_id(getattr(response, "headers", None))
        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code >= 400:
            text = ""
            try:
                text = response.read().decode("utf-8", errors="replace")
            except Exception:
                text = ""
            try:
                response.close()
            except Exception:
                pass
            raise LLMUpstreamError(
                _truncate(
                    _redact(
                        f"上游 LLM 服务返回 HTTP {status_code}: {text}", ctx.api_key
                    )
                )
            )
        return GatewayStream(
            ctx,
            body=body,
            client=client,
            response=response,
            request_id=request_id,
            started=started,
        )
    except Exception as exc:
        try:
            client.close()
        except Exception:
            pass
        if isinstance(exc, LLMUpstreamError):
            error_text = _truncate(_redact(str(exc), ctx.api_key))
        else:
            error_text = _truncate(
                _redact(f"调用上游 LLM 失败: {type(exc).__name__}: {exc}", ctx.api_key)
            )
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        try:
            _record_ctx_usage(
                session,
                ctx,
                operation=OPERATION_STREAM,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                request_id=request_id,
                status="failed",
                error=error_text,
                estimated=False,
                latency_ms=latency_ms,
            )
        finally:
            release_gateway_budget(ctx.user_id, ctx.currency, ctx.reserved_amount)
            ctx.reserved_amount = 0.0
        raise LLMUpstreamError(error_text) from exc


def models_payload(session: Session, user_id: int | None) -> dict[str, Any]:
    """返回 OpenAI /v1/models 兼容响应；未配置时抛出 LLMConfigError。"""
    if user_id is None:
        raise LLMConfigError("请启用多用户认证账号以配置个人 API")
    config = get_config(session, int(user_id))
    if config is None or not config.api_key_encrypted:
        raise LLMConfigError("尚未配置个人 LLM API，请先在智能体设置中填写配置")
    if not config.enabled:
        raise LLMConfigError("个人 LLM API 配置已停用，请先启用")
    preset = get_provider(config.provider) or PROVIDERS["deepseek"]
    if str(preset.get("api_style") or "openai") != "openai":
        label = preset.get("label") or config.provider
        raise GatewayRequestError(
            f"外部 Agent 模型网关仅支持 OpenAI 兼容服务商（当前：{label}）"
        )
    return {
        "object": "list",
        "data": [
            {
                "id": config.model,
                "object": "model",
                "created": 0,
                "owned_by": config.provider,
            }
        ],
    }
