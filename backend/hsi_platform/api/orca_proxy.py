from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote, urlparse

import httpx
import websockets
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import Response
from sqlalchemy import select

from ..config import get_settings
from ..db import get_session_factory
from ..models import User, UserSession
from ..services.agent.orca_runtime import get_orca_manager
from ..services.agent.providers import orca_web_client
from ..services.auth import require_admin, require_user
from ..services.observability import trusted_forwarded_proto

router = APIRouter(tags=["agent"])

def _orca_upstreams() -> tuple[str, str]:
    return get_orca_manager().effective_endpoint()
HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-encoding",
    "content-length", "host", "date", "server",
    # Never forward the platform session to the local Orca runtime.
    "cookie", "authorization",
}


def _authorization(cookie_token: str | None) -> str:
    """Return ``ok``, ``unauth`` or ``forbidden`` for the Orca proxy.

    Shared Orca can run terminals on the host, so only active admin sessions
    are allowed; researchers/viewers receive 403.
    """
    settings = get_settings()
    if settings.auth_disabled:
        return "ok"
    if not cookie_token:
        return "unauth"
    token_hash = hashlib.sha256(cookie_token.encode()).hexdigest()
    Session = get_session_factory()
    with Session() as session:
        record = session.scalar(
            select(UserSession).where(UserSession.token_hash == token_hash)
        )
        if record is None:
            return "unauth"
        expires = record.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires <= datetime.now(timezone.utc):
            return "unauth"
        user = session.get(User, record.user_id)
        if not (user and user.is_active):
            return "unauth"
        return "ok" if user.role == "admin" else "forbidden"


def _authorized(cookie_token: str | None) -> bool:
    return _authorization(cookie_token) == "ok"


def _proxied_pairing(request: Request) -> dict:
    """Return Orca's pairing data with the WS endpoint rewritten to /orca/ws."""
    direct = orca_web_client("127.0.0.1")
    fragment = unquote(urlparse(direct["url"]).fragment)
    marker = "pairing="
    if not fragment.startswith(marker):
        raise ValueError("Orca 返回了无法识别的配对链接")
    pairing = fragment[len(marker):]
    code = (parse_qs(urlparse(pairing).query).get("code") or [""])[0]
    try:
        data = json.loads(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)))
    except Exception as exc:
        raise ValueError("无法解析 Orca 配对码") from exc
    host = request.headers.get("host") or "127.0.0.1:8010"
    peer = request.client.host if request.client else ""
    forwarded = trusted_forwarded_proto(
        peer, request.headers.get("x-forwarded-proto") or "", get_settings()
    )
    scheme = forwarded or request.url.scheme or "http"
    data["endpoint"] = f"{'wss' if scheme == 'https' else 'ws'}://{host}/orca/ws"
    encoded = base64.urlsafe_b64encode(
        json.dumps(data, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return {
        **direct,
        "url": "/orca/web-index.html#pairing="
        + quote(f"orca://pair?code={encoded}", safe=""),
        "proxied": True,
        "endpoint": data["endpoint"],
    }


@router.get("/api/agent/orca/proxy-url", include_in_schema=False)
@router.get("/agent/orca/proxy-url")
def orca_proxy_url(request: Request, user=Depends(require_admin)):
    try:
        return _proxied_pairing(request)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.api_route("/orca/{path:path}", methods=["GET", "HEAD"])
async def orca_http_proxy(path: str, request: Request):
    token = request.cookies.get(get_settings().auth_cookie_name)
    auth_status = _authorization(token)
    if auth_status != "ok":
        if auth_status == "forbidden":
            return Response("需要管理员权限", status_code=403)
        return Response("请先登录", status_code=401)
    target = path or "web-index.html"
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in HOP_HEADERS
    }
    async with httpx.AsyncClient(timeout=45, follow_redirects=False) as client:
        try:
            upstream = await client.request(
                request.method,
                f"{_orca_upstreams()[0]}/{target}",
                params=request.query_params,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            return Response(f"Orca 代理失败: {exc}", status_code=502)
    response_headers = {
        key: value
        for key, value in upstream.headers.items()
        if key.lower() not in (HOP_HEADERS | {"content-type"})
    }
    location = response_headers.get("location")
    if location and location.startswith("/") and not location.startswith("/orca/"):
        response_headers["location"] = f"/orca{location}"
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type"),
    )


@router.websocket("/orca/ws")
async def orca_ws_proxy(websocket: WebSocket):
    token = websocket.cookies.get(get_settings().auth_cookie_name)
    if not _authorized(token):
        await websocket.close(code=1008)
        return
    subprotocols = websocket.scope.get("subprotocols") or None
    try:
        upstream = await websockets.connect(
            _orca_upstreams()[1],
            subprotocols=subprotocols,
            max_size=None,
            open_timeout=10,
        )
    except Exception:
        await websocket.close(code=1011)
        return
    await websocket.accept(subprotocol=upstream.subprotocol)

    async def client_to_upstream() -> None:
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("text") is not None:
                    await upstream.send(message["text"])
                elif message.get("bytes") is not None:
                    await upstream.send(message["bytes"])
        except Exception:
            pass

    async def upstream_to_client() -> None:
        try:
            async for message in upstream:
                if isinstance(message, bytes):
                    await websocket.send_bytes(message)
                else:
                    await websocket.send_text(message)
        except Exception:
            pass

    tasks = [
        asyncio.create_task(client_to_upstream()),
        asyncio.create_task(upstream_to_client()),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()
    finally:
        await upstream.close()
        try:
            await websocket.close()
        except Exception:
            pass
