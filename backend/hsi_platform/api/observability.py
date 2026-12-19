"""可观测性与客户端错误上报接口。"""

from __future__ import annotations

import hmac
import ipaddress
import json
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..services.audit import write_audit
from ..services.auth import current_user
from ..services.observability import (
    collect_detailed_health,
    get_request_id,
    render_metrics,
)

router = APIRouter(tags=["observability"])

METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
CLIENT_ERROR_DETAIL_LIMIT = 4000
CLIENT_ERROR_FIELD_LIMITS = {
    "message": 2000,
    "stack": 8000,
    "component_stack": 8000,
    "url": 500,
    "user_agent": 512,
}


class ClientErrorPayload(BaseModel):
    message: str = Field(max_length=2000)
    stack: str = Field(default="", max_length=8000)
    component_stack: str = Field(default="", max_length=8000)
    url: str = Field(default="", max_length=500)
    user_agent: str = Field(default="", max_length=512)

    @field_validator("message", "stack", "component_stack", "url", "user_agent", mode="before")
    @classmethod
    def _truncate_input(cls, value, info):
        # 服务端截断而不是直接拒绝过长的客户端错误，避免错误信息丢失。
        if isinstance(value, str):
            limit = CLIENT_ERROR_FIELD_LIMITS[info.field_name]
            return value[:limit]
        return value


def _client_host(request: Request) -> str:
    return request.client.host if request.client else ""


def _is_loopback_host(host: str) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _metrics_token_ok(request: Request, expected: str) -> bool:
    # 只接受 Authorization: Bearer，不接受 ?token= 查询参数，避免令牌进入
    # nginx/uvicorn/审计日志。
    authorization = request.headers.get("authorization") or ""
    if not authorization.lower().startswith("bearer "):
        return False
    candidate = authorization[7:].strip()
    if not candidate:
        return False
    try:
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


_client_error_lock = threading.Lock()
_client_error_events: dict[str, deque[float]] = {}
_CLIENT_ERROR_WINDOW_SECONDS = 60.0
_CLIENT_ERROR_MAX_PER_MINUTE = 20


def _check_client_error_rate(ip_address: str) -> None:
    now = time.monotonic()
    key = ip_address or "unknown"
    with _client_error_lock:
        queue = _client_error_events.get(key)
        if queue is None:
            queue = deque()
            _client_error_events[key] = queue
        while queue and now - queue[0] >= _CLIENT_ERROR_WINDOW_SECONDS:
            queue.popleft()
        if len(queue) >= _CLIENT_ERROR_MAX_PER_MINUTE:
            raise HTTPException(
                429,
                "客户端错误上报过于频繁，请稍后再试",
                headers={"Retry-After": "60"},
            )
        queue.append(now)
        if len(_client_error_events) > 5000:
            stale = [name for name, events in _client_error_events.items() if not events or now - events[-1] >= _CLIENT_ERROR_WINDOW_SECONDS]
            for name in stale[:1000]:
                _client_error_events.pop(name, None)


@router.get("/metrics")
def metrics(request: Request):
    """Prometheus 文本指标端点（无 /api 前缀）。"""
    settings = get_settings()
    if not bool(settings.metrics_enabled):
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    expected_token = str(settings.metrics_token or "").strip()
    if expected_token:
        if not _metrics_token_ok(request, expected_token):
            return JSONResponse(
                {"detail": "未授权访问监控指标"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
    elif not _is_loopback_host(_client_host(request)):
        return JSONResponse({"detail": "监控指标仅允许本机访问"}, status_code=403)

    body = render_metrics(settings)
    return Response(content=body, headers={"Content-Type": METRICS_CONTENT_TYPE})


@router.get("/api/health/detailed")
def health_detailed():
    """详细健康检查：始终返回 200 JSON，由 ok 字段表示整体状态。"""
    settings = get_settings()
    payload = collect_detailed_health(settings)
    payload["status"] = "ok" if payload.get("ok") else "degraded"
    payload["request_id"] = get_request_id()
    return payload


def _serialize_detail(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _trim_detail_field(data: dict, key: str) -> None:
    current = str(data.get(key) or "")
    if not current:
        return
    low, high = 0, len(current)
    while low < high:
        middle = (low + high + 1) // 2
        trial = dict(data)
        trial[key] = current[:middle]
        if len(_serialize_detail(trial)) <= CLIENT_ERROR_DETAIL_LIMIT:
            low = middle
        else:
            high = middle - 1
    data[key] = current[:low]


def build_client_error_detail(payload: ClientErrorPayload) -> str:
    """构造写入审计的 JSON，并确保不超过 audit detail 的 4000 字符上限。"""
    data: dict[str, object] = {
        "message": payload.message[: CLIENT_ERROR_FIELD_LIMITS["message"]],
        "stack": payload.stack[: CLIENT_ERROR_FIELD_LIMITS["stack"]],
        "component_stack": payload.component_stack[
            : CLIENT_ERROR_FIELD_LIMITS["component_stack"]
        ],
        "url": payload.url[: CLIENT_ERROR_FIELD_LIMITS["url"]],
        "truncated": False,
    }
    text = _serialize_detail(data)
    if len(text) > CLIENT_ERROR_DETAIL_LIMIT:
        data["truncated"] = True
        text = _serialize_detail(data)
        for key in ("component_stack", "stack", "message", "url"):
            if len(text) <= CLIENT_ERROR_DETAIL_LIMIT:
                break
            _trim_detail_field(data, key)
            text = _serialize_detail(data)
    return text


@router.post("/api/client-errors")
def report_client_error(
    payload: ClientErrorPayload,
    request: Request,
    session: Session = Depends(get_db),
):
    """接收前端未捕获错误；允许匿名访问，限流由通用 API 中间件覆盖。"""
    settings = get_settings()
    actor = None
    if not bool(settings.auth_disabled):
        try:
            actor = current_user(request, session)
            if actor is not None:
                session.commit()
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass
            actor = None

    ip_address = _client_host(request)
    _check_client_error_rate(ip_address)
    detail = build_client_error_detail(payload)
    write_audit(
        kind="client_error",
        actor=actor,
        actor_username=getattr(actor, "username", "") if actor is not None else "",
        method="POST",
        path="/api/client-errors",
        status_code=200,
        ip_address=ip_address,
        user_agent=(payload.user_agent or request.headers.get("user-agent") or "")[:512],
        detail=detail,
        entity_type="client",
        message="client_error",
    )
    return {"ok": True, "request_id": get_request_id()}
