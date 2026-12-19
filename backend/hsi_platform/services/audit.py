from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode

from sqlalchemy import select

from ..config import get_settings
from ..db import get_session_factory
from ..models import AuditEvent, User, UserSession, utcnow
from .auth import API_TOKEN_PREFIX, authenticate_api_token

logger = logging.getLogger(__name__)

AUDIT_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
AUTH_AUDIT_PATHS = {"/api/auth/login", "/api/auth/setup", "/api/auth/logout"}
SKIP_PATHS = {
    "/api/health",
    "/api/health/detailed",
    "/api/openapi.json",
    "/api/docs",
    "/api/auth/status",
    # 客户端错误上报由接口自身写入 kind=client_error 审计，避免通用中间件重复记录。
    "/api/client-errors",
}
READ_DEDUPE_SECONDS = 300
SSE_PATH = re.compile(r"^/api/runs/\d+/events$")


_SENSITIVE_QUERY_KEYS = {
    "token",
    "access_token",
    "api_key",
    "apikey",
    "key",
    "password",
    "passwd",
    "secret",
    "authorization",
}


def redact_query(query: str) -> str:
    """脱敏审计 detail 中的查询参数，避免 token/key/password 落入审计日志。"""
    raw = str(query or "").lstrip("?")
    if not raw:
        return ""
    try:
        pairs = parse_qsl(raw, keep_blank_values=True)
    except Exception:
        return "?<redacted>"
    redacted = []
    for key, value in pairs:
        if key.lower() in _SENSITIVE_QUERY_KEYS or any(
            token in key.lower() for token in ("secret", "password", "token", "api_key", "apikey")
        ):
            redacted.append((key, "***"))
        else:
            redacted.append((key, value))
    return "?" + urlencode(redacted, doseq=True)


def should_audit(method: str, path: str) -> bool:
    if method not in AUDIT_METHODS or not path.startswith("/api/"):
        return False
    if path in SKIP_PATHS or path in AUTH_AUDIT_PATHS:
        return False
    return not SSE_PATH.match(path)


def request_meta(request: Any) -> dict:
    return {
        "ip_address": request.client.host if request.client else "",
        "user_agent": (request.headers.get("user-agent") or "")[:512],
        "cookie_header": request.headers.get("cookie") or "",
        "authorization": request.headers.get("authorization") or "",
        "query": request.url.query,
        "path": request.url.path,
        "method": request.method,
    }


def _token_from_headers(cookie_header: str, authorization: str) -> str | None:
    if authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
        if bearer:
            return bearer
    if cookie_header:
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except Exception:
            cookies = SimpleCookie()
        item = cookies.get(get_settings().auth_cookie_name)
        if item is not None and item.value:
            return item.value
    return None


def _actor(session, cookie_header: str, authorization: str) -> User | None:
    token = _token_from_headers(cookie_header, authorization)
    if not token:
        return None
    record = session.scalar(
        select(UserSession).where(
            UserSession.token_hash == hashlib.sha256(token.encode()).hexdigest()
        )
    )
    if record is None:
        if token.startswith(API_TOKEN_PREFIX):
            return authenticate_api_token(session, token)
        return None
    user = session.get(User, record.user_id)
    return user if user is not None and user.is_active else None


def _entity(path: str) -> tuple[str, int | None]:
    parts = [unquote(part) for part in path.split("/") if part]
    if not parts or parts[0] != "api" or len(parts) < 2:
        return "", None
    entity_id = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else None
    return parts[1], entity_id


def write_audit(
    *,
    kind: str,
    actor: Any | None = None,
    actor_username: str = "",
    actor_role: str = "",
    method: str = "",
    path: str = "",
    status_code: int | None = None,
    ip_address: str = "",
    user_agent: str = "",
    duration_ms: int | None = None,
    detail: str = "",
    entity_type: str = "",
    entity_id: int | None = None,
    message: str = "",
) -> None:
    session = get_session_factory()()
    try:
        event = AuditEvent(
            kind=kind,
            entity_type=entity_type,
            entity_id=entity_id,
            message=message,
            actor_id=getattr(actor, "id", None),
            actor_username=actor_username or getattr(actor, "username", ""),
            actor_role=actor_role or getattr(actor, "role", ""),
            method=method,
            path=path,
            status_code=status_code,
            ip_address=ip_address,
            user_agent=user_agent,
            duration_ms=duration_ms,
            detail=detail[:4000],
            created_at=utcnow(),
        )
        session.add(event)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Failed to write audit event")
    finally:
        session.close()


def record_request(
    *,
    method: str,
    path: str,
    query: str,
    status_code: int,
    duration_ms: int,
    cookie_header: str,
    authorization: str,
    ip_address: str,
    user_agent: str,
) -> None:
    if not should_audit(method, path):
        return
    detail = redact_query(query) if query else ""
    session = get_session_factory()()
    try:
        actor = _actor(session, cookie_header, authorization)
        duplicate = False
        if method == "GET":
            conditions = [
                AuditEvent.method == "GET",
                AuditEvent.path == path,
                AuditEvent.detail == detail,
                AuditEvent.created_at >= utcnow() - timedelta(seconds=READ_DEDUPE_SECONDS),
            ]
            if actor is not None:
                conditions.append(AuditEvent.actor_id == actor.id)
            else:
                conditions.append(AuditEvent.actor_id.is_(None))
            duplicate = session.scalar(select(AuditEvent.id).where(*conditions).limit(1)) is not None
    finally:
        session.close()
    if duplicate:
        return
    entity_type, entity_id = _entity(path)
    write_audit(
        kind=method.lower(),
        actor=actor,
        method=method,
        path=path,
        status_code=status_code,
        ip_address=ip_address,
        user_agent=user_agent,
        duration_ms=duration_ms,
        detail=detail,
        entity_type=entity_type,
        entity_id=entity_id,
        message=f"{method} {path}",
    )


def record_auth_event(
    request: Any,
    *,
    kind: str,
    actor: Any | None = None,
    actor_username: str = "",
    status_code: int,
    detail: str = "",
) -> None:
    meta = request_meta(request)
    write_audit(
        kind=kind,
        actor=actor,
        actor_username=actor_username,
        method=meta["method"],
        path=meta["path"],
        status_code=status_code,
        ip_address=meta["ip_address"],
        user_agent=meta["user_agent"],
        detail=detail,
        entity_type="auth",
        message=f"{kind} {meta['path']}",
    )
