"""多提供商 LLM HTTP 客户端、用量记账与预算控制。"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import AgentUsageEvent, User, UserLLMConfig
from .llm_config import (
    PROVIDERS,
    _validate_base_url,
    decrypt_api_key,
    get_config,
    get_provider,
    month_bounds,
    suggested_price_for,
)

_REQUEST_ID_HEADERS = {"x-request-id", "request-id", "x-amzn-requestid"}
_KEY_QUERY_RE = re.compile(r"([?&]key=)[^&\s\"']+", re.I)
_budget_lock = threading.Lock()
_budget_reserved: dict[tuple[int, str], float] = {}


def _reserve_budget(user_id: int, currency: str, amount: float) -> float:
    """按用户+币种预留本次调用最坏情况费用，防止并发/单次调用突破预算。"""
    if amount <= 0:
        return 0.0
    key = (int(user_id), str(currency or "CNY"))
    with _budget_lock:
        _budget_reserved[key] = float(_budget_reserved.get(key, 0.0)) + float(amount)
    return float(amount)


def _release_budget(user_id: int, currency: str, amount: float) -> None:
    if amount <= 0:
        return
    key = (int(user_id), str(currency or "CNY"))
    with _budget_lock:
        remaining = float(_budget_reserved.get(key, 0.0)) - float(amount)
        if remaining <= 0.0000001:
            _budget_reserved.pop(key, None)
        else:
            _budget_reserved[key] = remaining


def _reserved_budget(user_id: int, currency: str) -> float:
    key = (int(user_id), str(currency or "CNY"))
    with _budget_lock:
        return float(_budget_reserved.get(key, 0.0))


def _reserve_budget_atomic(
    user_id: int,
    currency: str,
    *,
    spent: float,
    budget: float,
    amount: float,
) -> float:
    """Atomically check remaining budget and reserve ``amount`` under one lock.

    Checking ``spent + reserved`` and inserting the reservation in a single
    critical section closes the TOCTOU window between concurrent callers.
    Raises :class:`LLMBudgetExceeded` without reserving when over budget.
    """
    amount = max(0.0, float(amount))
    spent = float(spent)
    budget = float(budget)
    key = (int(user_id), str(currency or "CNY"))
    with _budget_lock:
        reserved_now = float(_budget_reserved.get(key, 0.0))
        if spent >= budget or spent + reserved_now + amount > budget:
            detail = (
                f"本月 LLM 预算不足（币种 {currency}）："
                f"已用 {spent:.4f} + 进行中预留 {reserved_now:.4f} + 本次预估上限 "
                f"{amount:.4f} / 预算 {budget:.4f} {currency}"
            )
            raise LLMBudgetExceeded(detail)
        if amount > 0:
            _budget_reserved[key] = reserved_now + amount
    return amount


class LLMError(Exception):
    """智能体 LLM 相关异常基类。"""

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail or message


class LLMConfigError(LLMError):
    """个人 LLM 配置缺失、停用或密钥不可用。"""


class LLMBudgetExceeded(LLMError):
    """本月预算已用尽。"""


class LLMUpstreamError(LLMError):
    """上游 LLM 服务请求或响应解析失败。"""


def _redact(text: str, api_key: str) -> str:
    """从错误文本中移除明文密钥及 URL query 中的 key。"""
    value = str(text or "")
    if api_key:
        value = value.replace(api_key, "***")
        encoded = quote(api_key, safe="")
        if encoded and encoded != api_key:
            value = value.replace(encoded, "***")
    value = _KEY_QUERY_RE.sub(r"\1***", value)
    return value


def _truncate(text: str, limit: int = 500) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _header_request_id(headers: Any) -> str:
    if not headers:
        return ""
    try:
        items = headers.items()
    except AttributeError:
        return ""
    for key, value in items:
        if str(key).lower() in _REQUEST_ID_HEADERS and value:
            return str(value)[:64]
    return ""


def _response_json_request_id(style: str, data: dict[str, Any]) -> str:
    if style == "google":
        value = data.get("responseId")
    else:
        value = data.get("id")
    return str(value or "")[:64]


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _normalize_messages(messages: list[dict[str, Any]] | list[Any]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in messages or []:
        if isinstance(item, dict):
            role = str(item.get("role", "user") or "user").strip().lower()
            content = item.get("content", "")
            if isinstance(content, list):
                parts: list[str] = []
                for part in content:
                    if isinstance(part, dict):
                        parts.append(str(part.get("text", "")))
                    else:
                        parts.append(str(part))
                content = "".join(parts)
            normalized.append({"role": role, "content": str(content or "")})
        else:
            normalized.append({"role": "user", "content": str(item)})
    return normalized


def _openai_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _anthropic_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/v1/messages"):
        return base
    if base.endswith("/v1"):
        return f"{base}/messages"
    return f"{base}/v1/messages"


def _google_url(base_url: str, model: str) -> str:
    base = base_url.rstrip("/")
    encoded_model = quote(model, safe="-_.")
    if base.endswith(":generateContent"):
        return base
    if base.endswith("/v1beta/models"):
        return f"{base}/{encoded_model}:generateContent"
    if base.endswith("/v1beta"):
        return f"{base}/models/{encoded_model}:generateContent"
    return f"{base}/v1beta/models/{encoded_model}:generateContent"


def _build_request(
    *,
    api_style: str,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    if api_style == "anthropic":
        system_parts = [item["content"] for item in messages if item["role"] == "system"]
        conversation = []
        for item in messages:
            if item["role"] == "system":
                continue
            role = "assistant" if item["role"] == "assistant" else "user"
            conversation.append({"role": role, "content": item["content"]})
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "messages": conversation,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        return _anthropic_url(base_url), headers, payload

    if api_style == "google":
        system_parts = [item["content"] for item in messages if item["role"] == "system"]
        contents = []
        for item in messages:
            if item["role"] == "system":
                continue
            role = "model" if item["role"] in {"assistant", "model"} else "user"
            contents.append({"role": role, "parts": [{"text": item["content"]}]})
        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": float(temperature),
                "maxOutputTokens": int(max_tokens),
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        url = _google_url(base_url, model)
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}key={quote(api_key, safe='')}"
        headers = {"content-type": "application/json"}
        return url, headers, payload

    # 默认 OpenAI 兼容风格（deepseek/openai/qwen/moonshot/zhipu/custom 等）。
    payload = {
        "model": model,
        "messages": messages,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "content-type": "application/json",
    }
    return _openai_url(base_url), headers, payload


def _parse_response(
    api_style: str, data: dict[str, Any]
) -> tuple[str, int | None, int | None, int | None]:
    if api_style == "anthropic":
        blocks = data.get("content") or []
        if isinstance(blocks, str):
            content = blocks
        else:
            texts = []
            for block in blocks:
                if isinstance(block, dict) and ("text" in block or block.get("type") == "text"):
                    texts.append(str(block.get("text") or ""))
            content = "".join(texts)
        usage = data.get("usage") or {}
        prompt = _as_int(usage.get("input_tokens"))
        completion = _as_int(usage.get("output_tokens"))
        total = _as_int(usage.get("total_tokens"))
        return content, prompt, completion, total

    if api_style == "google":
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            raise ValueError("上游响应缺少 candidates")
        content_data = candidates[0].get("content") or {}
        parts = (content_data.get("parts") or []) if isinstance(content_data, dict) else []
        texts = []
        for part in parts:
            if isinstance(part, dict):
                texts.append(str(part.get("text") or ""))
        content = "".join(texts)
        usage = data.get("usageMetadata") or {}
        prompt = _as_int(usage.get("promptTokenCount"))
        completion = _as_int(usage.get("candidatesTokenCount"))
        total = _as_int(usage.get("totalTokenCount"))
        return content, prompt, completion, total

    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise ValueError("上游响应缺少 choices")
    message = choices[0].get("message") or {}
    raw_content = message.get("content") if isinstance(message, dict) else ""
    if isinstance(raw_content, list):
        raw_content = "".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part)
            for part in raw_content
        )
    content = str(raw_content or "")
    usage = data.get("usage") or {}
    prompt = _as_int(usage.get("prompt_tokens"))
    completion = _as_int(usage.get("completion_tokens"))
    total = _as_int(usage.get("total_tokens"))
    return content, prompt, completion, total


def _resolve_pricing(config) -> tuple[float, float, bool]:
    """确定单价快照：配置价优先，其次提供商预设，否则 0 且标记未知。"""
    configured_input = float(config.input_price_per_million or 0.0)
    configured_output = float(config.output_price_per_million or 0.0)
    if configured_input > 0 or configured_output > 0:
        return configured_input, configured_output, True
    suggested = suggested_price_for(config.provider, config.model)
    if suggested:
        return (
            float(suggested.get("input", 0.0)),
            float(suggested.get("output", 0.0)),
            True,
        )
    return 0.0, 0.0, False


def _month_spent(
    session: Session, user_id: int | None, currency: str, start, end
) -> float:
    value = session.scalar(
        select(func.coalesce(func.sum(AgentUsageEvent.total_cost), 0.0)).where(
            AgentUsageEvent.user_id == user_id,
            AgentUsageEvent.currency == currency,
            AgentUsageEvent.created_at >= start,
            AgentUsageEvent.created_at < end,
        )
    )
    return float(value or 0.0)


def _record_usage(
    session: Session,
    *,
    user_id: int | None,
    task_id: int | None,
    provider: str,
    model: str,
    operation: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    input_cost: float,
    output_cost: float,
    total_cost: float,
    currency: str,
    price_input: float,
    price_output: float,
    status: str,
    error: str,
    request_id: str,
    meta: dict[str, Any],
) -> AgentUsageEvent:
    event = AgentUsageEvent(
        user_id=user_id,
        task_id=task_id,
        provider=provider[:32],
        model=model[:128],
        operation=str(operation or "")[:64],
        prompt_tokens=int(prompt_tokens),
        completion_tokens=int(completion_tokens),
        total_tokens=int(total_tokens),
        input_cost=float(input_cost),
        output_cost=float(output_cost),
        total_cost=float(total_cost),
        currency=currency[:8],
        price_input_per_million=float(price_input),
        price_output_per_million=float(price_output),
        status=status[:16],
        error=error,
        request_id=str(request_id or "")[:64],
        meta_json=json.dumps(meta, ensure_ascii=False, default=str),
    )
    session.add(event)
    # 账本必须独立落库，即使调用方随后回滚工作流也要保留扣费记录。
    session.commit()
    return event


def chat_completion(
    session: Session,
    user_id: int | None,
    messages: list[dict[str, Any]],
    *,
    operation: str,
    task_id: int | None = None,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """调用用户配置的 LLM 提供商，并把成功/失败都写入独立用量账本。"""
    started = time.perf_counter()
    if user_id is None:
        raise LLMConfigError("请启用多用户认证账号以配置个人 API")
    config = get_config(session, user_id)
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
    base_url = (config.base_url or preset.get("default_base_url") or "").strip()
    if not base_url:
        raise LLMConfigError("尚未填写 LLM Base URL，请先完善个人 API 配置")
    try:
        _validate_base_url(base_url)
    except ValueError as exc:
        raise LLMConfigError(str(exc)) from exc

    normalized = _normalize_messages(messages)
    price_in, price_out, pricing_known = _resolve_pricing(config)
    budget = float(config.monthly_budget or 0.0)
    reserved_amount = 0.0
    if budget > 0:
        month_start, month_end, _ = month_bounds(None)
        spent = _month_spent(session, user_id, config.currency, month_start, month_end)
        prompt_chars = sum(len(item["content"]) for item in normalized)
        # 预算预估取保守上界：按字符数上限估算 prompt token（中文约 1 token/字），
        # 输出按 max_tokens 上限估算，避免单次/并发调用突破月度预算。
        estimated_prompt_tokens = max(1, prompt_chars)
        estimated_max_cost = (
            estimated_prompt_tokens * price_in + max(0, int(max_tokens)) * price_out
        ) / 1_000_000
        reserved_amount = _reserve_budget_atomic(
            user_id,
            config.currency,
            spent=spent,
            budget=budget,
            amount=estimated_max_cost,
        )
    request_id = ""

    try:
        url, headers, payload = _build_request(
            api_style=api_style,
            base_url=base_url,
            api_key=api_key,
            model=config.model,
            messages=normalized,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.post(url, headers=headers, json=payload)
        request_id = _header_request_id(getattr(response, "headers", None))
        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code >= 400:
            body = ""
            try:
                body = str(response.text or "")
            except Exception:
                body = ""
            raise LLMUpstreamError(
                _truncate(
                    _redact(f"上游 LLM 服务返回 HTTP {status_code}: {body}", api_key)
                )
            )
        try:
            data = response.json()
        except Exception as exc:
            body = ""
            try:
                body = str(response.text or "")
            except Exception:
                body = ""
            raise LLMUpstreamError(
                _truncate(
                    _redact(f"上游 LLM 响应不是有效 JSON: {body or exc}", api_key)
                )
            ) from exc
        if not isinstance(data, dict):
            raise ValueError("上游响应 JSON 不是对象")
        content, prompt_tokens, completion_tokens, total_tokens = _parse_response(
            api_style, data
        )
        request_id = request_id or _response_json_request_id(api_style, data)
    except LLMUpstreamError as exc:
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        error_text = _truncate(_redact(str(exc), api_key))
        try:
            _record_usage(
                session,
                user_id=user_id,
                task_id=task_id,
                provider=config.provider,
                model=config.model,
                operation=operation,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                input_cost=0.0,
                output_cost=0.0,
                total_cost=0.0,
                currency=config.currency,
                price_input=price_in,
                price_output=price_out,
                status="failed",
                error=error_text,
                request_id=request_id,
                meta={
                    "pricing_known": pricing_known,
                    "usage_estimated": False,
                    "latency_ms": latency_ms,
                },
            )
        finally:
            _release_budget(user_id, config.currency, reserved_amount)
            reserved_amount = 0.0
        raise LLMUpstreamError(error_text) from exc
    except Exception as exc:
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        error_text = _truncate(
            _redact(f"调用上游 LLM 失败: {type(exc).__name__}: {exc}", api_key)
        )
        try:
            _record_usage(
                session,
                user_id=user_id,
                task_id=task_id,
                provider=config.provider,
                model=config.model,
                operation=operation,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                input_cost=0.0,
                output_cost=0.0,
                total_cost=0.0,
                currency=config.currency,
                price_input=price_in,
                price_output=price_out,
                status="failed",
                error=error_text,
                request_id=request_id,
                meta={
                    "pricing_known": pricing_known,
                    "usage_estimated": False,
                    "latency_ms": latency_ms,
                },
            )
        finally:
            _release_budget(user_id, config.currency, reserved_amount)
            reserved_amount = 0.0
        raise LLMUpstreamError(error_text) from exc

    estimated = False
    if prompt_tokens is None:
        prompt_chars = sum(len(item["content"]) for item in normalized)
        prompt_tokens = prompt_chars // 4
        estimated = True
    if completion_tokens is None:
        completion_tokens = len(content) // 4
        estimated = True
    if total_tokens is None:
        total_tokens = prompt_tokens + completion_tokens
    prompt_tokens = max(0, int(prompt_tokens))
    completion_tokens = max(0, int(completion_tokens))
    total_tokens = max(0, int(total_tokens))

    input_cost = prompt_tokens / 1_000_000 * price_in
    output_cost = completion_tokens / 1_000_000 * price_out
    total_cost = input_cost + output_cost
    latency_ms = int(round((time.perf_counter() - started) * 1000))
    meta = {
        "pricing_known": pricing_known,
        "usage_estimated": estimated,
        "latency_ms": latency_ms,
    }
    try:
        event = _record_usage(
            session,
            user_id=user_id,
            task_id=task_id,
            provider=config.provider,
            model=config.model,
            operation=operation,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            input_cost=input_cost,
            output_cost=output_cost,
            total_cost=total_cost,
            currency=config.currency,
            price_input=price_in,
            price_output=price_out,
            status="ok",
            error="",
            request_id=request_id,
            meta=meta,
        )
    finally:
        _release_budget(user_id, config.currency, reserved_amount)
        reserved_amount = 0.0
    usage = {
        "provider": config.provider,
        "model": config.model,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "input_cost": input_cost,
        "output_cost": output_cost,
        "total_cost": total_cost,
        "currency": config.currency,
    }
    return {
        "content": content,
        "provider": config.provider,
        "model": config.model,
        "usage": usage,
        "usage_event_id": event.id,
        "latency_ms": latency_ms,
        "estimated": estimated,
    }


def reserve_gateway_budget(
    session: Session,
    *,
    user_id: int | None,
    config,
    prompt_chars: int,
    max_output_tokens: int,
) -> float:
    """Reserve a conservative worst-case budget before an external agent call."""
    if user_id is None:
        raise LLMConfigError("请启用多用户认证账号以配置个人 API")
    price_in, price_out, _ = _resolve_pricing(config)
    budget = float(config.monthly_budget or 0.0)
    if budget <= 0:
        return 0.0
    month_start, month_end, _ = month_bounds(None)
    spent = _month_spent(session, user_id, config.currency, month_start, month_end)
    estimated_prompt_tokens = max(1, int(prompt_chars))
    estimated_max_cost = (
        estimated_prompt_tokens * price_in
        + max(0, int(max_output_tokens)) * price_out
    ) / 1_000_000
    return _reserve_budget_atomic(
        user_id,
        config.currency,
        spent=spent,
        budget=budget,
        amount=estimated_max_cost,
    )


def release_gateway_budget(
    user_id: int | None, currency: str, amount: float
) -> None:
    if user_id is None or amount <= 0:
        return
    _release_budget(user_id, currency, amount)


def record_gateway_usage(
    session: Session,
    *,
    user_id: int | None,
    provider: str,
    model: str,
    currency: str,
    price_input: float,
    price_output: float,
    pricing_known: bool,
    operation: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    request_id: str,
    status: str,
    error: str,
    meta: dict[str, Any] | None = None,
) -> AgentUsageEvent:
    """Write an external-agent gateway call to the per-user ledger."""
    prompt_tokens = max(0, int(prompt_tokens))
    completion_tokens = max(0, int(completion_tokens))
    total_tokens = max(0, int(total_tokens or (prompt_tokens + completion_tokens)))
    input_cost = prompt_tokens / 1_000_000 * float(price_input)
    output_cost = completion_tokens / 1_000_000 * float(price_output)
    total_cost = input_cost + output_cost
    merged_meta = dict(meta or {})
    merged_meta["pricing_known"] = bool(pricing_known)
    return _record_usage(
        session,
        user_id=user_id,
        task_id=None,
        provider=provider,
        model=model,
        operation=operation,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        input_cost=input_cost,
        output_cost=output_cost,
        total_cost=total_cost,
        currency=currency,
        price_input=float(price_input),
        price_output=float(price_output),
        status=status,
        error=error,
        request_id=request_id,
        meta=merged_meta,
    )


def test_connection(session: Session, user_id: int | None) -> dict[str, Any]:
    """使用已保存的个人配置发送一次最小请求以验证连通性。"""
    result = chat_completion(
        session,
        user_id,
        [{"role": "user", "content": "Reply with OK."}],
        operation="config:test",
        max_tokens=8,
    )
    return {
        "ok": True,
        "reply": result["content"],
        "provider": result["provider"],
        "model": result["model"],
        "usage": result["usage"],
        "latency_ms": result["latency_ms"],
    }


def _event_payload(event: AgentUsageEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "task_id": event.task_id,
        "operation": event.operation,
        "provider": event.provider,
        "model": event.model,
        "prompt_tokens": int(event.prompt_tokens or 0),
        "completion_tokens": int(event.completion_tokens or 0),
        "total_tokens": int(event.total_tokens or 0),
        "input_cost": float(event.input_cost or 0.0),
        "output_cost": float(event.output_cost or 0.0),
        "total_cost": float(event.total_cost or 0.0),
        "currency": event.currency,
        "status": event.status,
        "error": event.error,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def _aggregate_rows(
    session: Session, conditions: tuple[Any, ...]
) -> tuple[int, int, int, int, dict[str, float]]:
    rows = session.execute(
        select(
            AgentUsageEvent.currency,
            func.count(AgentUsageEvent.id),
            func.coalesce(func.sum(AgentUsageEvent.prompt_tokens), 0),
            func.coalesce(func.sum(AgentUsageEvent.completion_tokens), 0),
            func.coalesce(func.sum(AgentUsageEvent.total_tokens), 0),
            func.coalesce(func.sum(AgentUsageEvent.total_cost), 0.0),
        )
        .where(*conditions)
        .group_by(AgentUsageEvent.currency)
    ).all()
    requests = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    cost_by_currency: dict[str, float] = {}
    for currency, count, prompt, completion, total, cost in rows:
        requests += int(count or 0)
        prompt_tokens += int(prompt or 0)
        completion_tokens += int(completion or 0)
        total_tokens += int(total or 0)
        cost_by_currency[str(currency or "CNY")] = float(cost or 0.0)
    return requests, prompt_tokens, completion_tokens, total_tokens, cost_by_currency


def usage_summary(
    session: Session,
    user_id: int | None,
    month: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """返回个人 LLM 用量汇总、预算状态与分页明细。"""
    start, end, label = month_bounds(month)
    config = get_config(session, user_id)
    currency = config.currency if config is not None else "CNY"
    user_condition = AgentUsageEvent.user_id == user_id
    month_conditions = (
        user_condition,
        AgentUsageEvent.created_at >= start,
        AgentUsageEvent.created_at < end,
    )
    (
        month_requests,
        month_prompt_tokens,
        month_completion_tokens,
        month_total_tokens,
        month_cost_by_currency,
    ) = _aggregate_rows(session, month_conditions)
    all_requests, _, _, all_total_tokens, all_cost_by_currency = _aggregate_rows(
        session, (user_condition,)
    )
    if config is not None:
        month_cost = float(month_cost_by_currency.get(currency, 0.0))
    else:
        month_cost = float(sum(month_cost_by_currency.values()))

    monthly_budget = float(config.monthly_budget or 0.0) if config is not None else 0.0
    spent = float(month_cost_by_currency.get(currency, 0.0))
    remaining = None
    used_percent = None
    exceeded = False
    if monthly_budget > 0:
        remaining = max(monthly_budget - spent, 0.0)
        used_percent = round(spent / monthly_budget * 100.0, 2)
        exceeded = spent >= monthly_budget

    total = int(
        session.scalar(
            select(func.count(AgentUsageEvent.id)).where(*month_conditions)
        )
        or 0
    )
    page_limit = max(1, int(limit))
    page_offset = max(0, int(offset))
    events = session.scalars(
        select(AgentUsageEvent)
        .where(*month_conditions)
        .order_by(AgentUsageEvent.created_at.desc(), AgentUsageEvent.id.desc())
        .offset(page_offset)
        .limit(page_limit)
    ).all()

    return {
        "month": label,
        "currency": currency,
        "summary": {
            "month_requests": month_requests,
            "month_prompt_tokens": month_prompt_tokens,
            "month_completion_tokens": month_completion_tokens,
            "month_total_tokens": month_total_tokens,
            "month_cost": month_cost,
            "month_cost_by_currency": month_cost_by_currency,
            "all_requests": all_requests,
            "all_total_tokens": all_total_tokens,
            "all_cost_by_currency": all_cost_by_currency,
        },
        "budget": {
            "monthly_budget": monthly_budget,
            "currency": currency,
            "spent": spent,
            "remaining": remaining,
            "used_percent": used_percent,
            "exceeded": exceeded,
        },
        "items": [_event_payload(event) for event in events],
        "total": total,
    }


def billing_overview(
    session: Session, month: str | None = None
) -> dict[str, Any]:
    """管理员视角：按用户汇总当月 LLM 用量与费用。"""
    start, end, label = month_bounds(month)
    users = session.scalars(select(User).order_by(User.id)).all()
    configs = {
        config.user_id: config
        for config in session.scalars(select(UserLLMConfig)).all()
    }

    month_rows = session.execute(
        select(
            AgentUsageEvent.user_id,
            AgentUsageEvent.currency,
            func.count(AgentUsageEvent.id),
            func.coalesce(func.sum(AgentUsageEvent.prompt_tokens), 0),
            func.coalesce(func.sum(AgentUsageEvent.completion_tokens), 0),
            func.coalesce(func.sum(AgentUsageEvent.total_tokens), 0),
            func.coalesce(func.sum(AgentUsageEvent.total_cost), 0.0),
        )
        .where(
            AgentUsageEvent.created_at >= start,
            AgentUsageEvent.created_at < end,
        )
        .group_by(AgentUsageEvent.user_id, AgentUsageEvent.currency)
    ).all()
    month_stats: dict[int, dict[str, Any]] = {}
    for (
        user_id,
        currency,
        count,
        prompt,
        completion,
        total,
        cost,
    ) in month_rows:
        if user_id is None:
            continue
        stats = month_stats.setdefault(
            int(user_id),
            {
                "requests": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_by_currency": {},
            },
        )
        stats["requests"] += int(count or 0)
        stats["prompt_tokens"] += int(prompt or 0)
        stats["completion_tokens"] += int(completion or 0)
        stats["total_tokens"] += int(total or 0)
        code = str(currency or "CNY")
        stats["cost_by_currency"][code] = float(cost or 0.0)

    all_cost_rows = session.execute(
        select(
            AgentUsageEvent.user_id,
            AgentUsageEvent.currency,
            func.coalesce(func.sum(AgentUsageEvent.total_cost), 0.0),
        ).group_by(AgentUsageEvent.user_id, AgentUsageEvent.currency)
    ).all()
    all_cost_by_user_currency: dict[int, dict[str, float]] = {}
    for user_id, currency_code, cost in all_cost_rows:
        if user_id is None:
            continue
        bucket = all_cost_by_user_currency.setdefault(int(user_id), {})
        code = str(currency_code or "CNY")
        bucket[code] = float(cost or 0.0)
    last_used_rows = session.execute(
        select(
            AgentUsageEvent.user_id,
            func.max(AgentUsageEvent.created_at),
        ).group_by(AgentUsageEvent.user_id)
    ).all()
    last_used_by_user = {
        int(user_id): last
        for user_id, last in last_used_rows
        if user_id is not None
    }

    items: list[dict[str, Any]] = []
    totals = {
        "requests": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cost_by_currency": {},
    }
    for user in users:
        config = configs.get(user.id)
        stats = month_stats.get(user.id) or {
            "requests": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_by_currency": {},
        }
        currency = config.currency if config is not None else "CNY"
        cost_by_currency = dict(stats["cost_by_currency"])
        if config is not None:
            cost = float(cost_by_currency.get(currency, 0.0))
        else:
            cost = float(sum(cost_by_currency.values()))
        monthly_budget = float(config.monthly_budget or 0.0) if config is not None else 0.0
        budget_used_percent = (
            round(cost / monthly_budget * 100.0, 2)
            if monthly_budget > 0
            else None
        )
        last_used = last_used_by_user.get(user.id)
        all_time_by_currency = dict(
            all_cost_by_user_currency.get(user.id, {})
        )
        if config is not None:
            total_cost_all_time = float(all_time_by_currency.get(currency, 0.0))
        else:
            total_cost_all_time = float(sum(all_time_by_currency.values()))
        items.append(
            {
                "user_id": user.id,
                "username": user.username,
                "display_name": user.display_name or user.username,
                "role": user.role,
                "configured": bool(config is not None and config.api_key_encrypted),
                "provider": config.provider if config is not None else "",
                "model": config.model if config is not None else "",
                "currency": currency,
                "monthly_budget": monthly_budget,
                "requests": stats["requests"],
                "prompt_tokens": stats["prompt_tokens"],
                "completion_tokens": stats["completion_tokens"],
                "total_tokens": stats["total_tokens"],
                "cost": cost,
                "cost_by_currency": cost_by_currency,
                "total_cost_all_time": total_cost_all_time,
                "total_cost_all_time_by_currency": all_time_by_currency,
                "budget_used_percent": budget_used_percent,
                "last_used_at": last_used.isoformat() if last_used else None,
            }
        )
        totals["requests"] += stats["requests"]
        totals["prompt_tokens"] += stats["prompt_tokens"]
        totals["completion_tokens"] += stats["completion_tokens"]
        totals["total_tokens"] += stats["total_tokens"]
        for code, value in cost_by_currency.items():
            totals["cost_by_currency"][code] = (
                totals["cost_by_currency"].get(code, 0.0) + value
            )

    return {"month": label, "users": items, "totals": totals}
