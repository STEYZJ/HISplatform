"""通用 API 限流中间件与线程安全内存滑动窗口。

桶划分：
* general：所有未豁免的 /api/ 请求（api_rate_limit_per_minute）；
* heavy：非 GET/HEAD/OPTIONS 的写请求（heavy_rate_limit_per_minute）；
* upload：上传/导入类路径（upload_rate_limit_per_minute）。

同一请求可同时计入 general 与对应分类桶，任一桶超限即返回 429。
身份优先使用认证 token 的 sha256 前 16 位，否则使用真实客户端 IP。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable

from ..config import get_settings

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60.0
# 探针/状态接口不参与通用限流，避免监控请求消耗额度；
# 登录相关接口已有专门限流与审计，避免双重 429。
EXEMPT_PATHS = {
    "/api/health",
    "/api/health/live",
    "/api/health/ready",
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/setup",
    "/api/auth/logout",
}
UPLOAD_PATH_MARKERS = (
    "/upload",
    "/upload-archive",
    "/import-package",
    "/import-bundle",
    "/import-local",
    "datasets/ingest",
)


def _now() -> float:
    """单调时钟，便于测试 monkeypatch。"""
    return time.monotonic()


def is_upload_path(path: str) -> bool:
    path = path or ""
    return any(marker in path for marker in UPLOAD_PATH_MARKERS)


def should_limit_path(path: str) -> bool:
    path = path or ""
    if not path.startswith("/api/"):
        return False
    return path not in EXEMPT_PATHS


def _header_value(headers: Iterable[tuple[bytes, bytes]], name: bytes) -> str:
    target = name.lower()
    for key, value in headers or ():
        try:
            if key.lower() == target:
                return value.decode("latin-1", "replace")
        except Exception:
            continue
    return ""


def _identity_from_scope(scope: dict, settings: Any) -> str:
    """限流身份使用已验证层（可信代理解析后）的客户端 IP。

    不直接信任请求自带的 Cookie/Bearer 字符串作为身份，否则匿名攻击者每次
    更换随机 token 就能获得新桶绕过限流；认证会话的细粒度约束由登录限流和
    业务权限负责。
    """
    client = scope.get("client")
    host = str(client[0]) if client and client[0] else "unknown"
    return f"ip:{host}"


@dataclass
class RateLimitDecision:
    allowed: bool = True
    bucket: str = ""
    limit: int = 0
    remaining: int = 0
    reset_seconds: int = 0

    def headers(self) -> dict[str, str]:
        if not self.bucket or self.limit <= 0:
            return {}
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, int(self.remaining))),
            "X-RateLimit-Reset": str(max(1, int(self.reset_seconds))),
        }

    def response_headers(self) -> dict[str, str]:
        headers = self.headers()
        if not self.allowed and self.bucket:
            headers["Retry-After"] = str(max(1, int(self.reset_seconds)))
        return headers


class SlidingWindowRateLimiter:
    """线程安全内存滑动窗口限流器。"""

    _PURGE_INTERVAL_OPERATIONS = 256

    def __init__(
        self,
        window_seconds: float = WINDOW_SECONDS,
        max_entries: int = 100_000,
    ) -> None:
        self.window_seconds = max(1.0, float(window_seconds))
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], deque[float]] = {}
        self._operations = 0

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
            self._operations = 0

    def _prune(self, queue: deque[float], now: float) -> None:
        while queue and now - queue[0] >= self.window_seconds:
            queue.popleft()

    def _purge_stale_locked(self, now: float) -> None:
        stale_keys = []
        for key, queue in self._entries.items():
            self._prune(queue, now)
            if not queue:
                stale_keys.append(key)
        for key in stale_keys:
            self._entries.pop(key, None)

    def _reset_seconds(self, oldest: float, now: float) -> int:
        return max(1, int(math.ceil(oldest + self.window_seconds - now)))

    def check_and_consume(
        self,
        identity: str,
        method: str,
        path: str,
        settings: Any | None = None,
        *,
        now: float | None = None,
    ) -> RateLimitDecision:
        settings = settings or get_settings()
        if not bool(getattr(settings, "rate_limit_enabled", True)):
            return RateLimitDecision(allowed=True)
        if not should_limit_path(path):
            return RateLimitDecision(allowed=True)

        method = (method or "GET").upper()
        limits: list[tuple[str, int]] = []
        general = int(getattr(settings, "api_rate_limit_per_minute", 600) or 0)
        if general > 0:
            limits.append(("general", general))
        if method not in {"GET", "HEAD", "OPTIONS"}:
            heavy = int(getattr(settings, "heavy_rate_limit_per_minute", 60) or 0)
            if heavy > 0:
                limits.append(("heavy", heavy))
        if is_upload_path(path):
            upload = int(getattr(settings, "upload_rate_limit_per_minute", 30) or 0)
            if upload > 0:
                limits.append(("upload", upload))
        if not limits:
            return RateLimitDecision(allowed=True)

        current = _now() if now is None else float(now)
        with self._lock:
            self._operations += 1
            if (
                self._operations % self._PURGE_INTERVAL_OPERATIONS == 0
                or len(self._entries) > self._max_entries
            ):
                self._purge_stale_locked(current)

            candidates: list[tuple[str, tuple[str, str], RateLimitDecision]] = []
            for bucket_name, limit in limits:
                key = (bucket_name, identity)
                queue = self._entries.get(key)
                if queue is not None:
                    self._prune(queue, current)
                    if not queue:
                        self._entries.pop(key, None)
                        queue = None
                count = len(queue) if queue is not None else 0
                if count >= limit:
                    oldest = queue[0] if queue is not None else current
                    return RateLimitDecision(
                        allowed=False,
                        bucket=bucket_name,
                        limit=limit,
                        remaining=0,
                        reset_seconds=self._reset_seconds(oldest, current),
                    )
                oldest = queue[0] if queue is not None else current
                candidates.append(
                    (
                        bucket_name,
                        key,
                        RateLimitDecision(
                            allowed=True,
                            bucket=bucket_name,
                            limit=limit,
                            remaining=max(0, limit - count - 1),
                            reset_seconds=self._reset_seconds(oldest, current),
                        ),
                    )
                )

            for bucket_name, key in ((name, key) for name, key, _ in candidates):
                queue = self._entries.get(key)
                if queue is None:
                    if len(self._entries) >= self._max_entries:
                        # 容量压力下淘汰最早插入的键（LRU 近似），而不是对
                        # 新键 fail-open 静默放行。
                        try:
                            oldest_key = next(iter(self._entries))
                            self._entries.pop(oldest_key, None)
                        except StopIteration:
                            pass
                    queue = deque()
                    self._entries[key] = queue
                queue.append(current)

            # 默认返回剩余额度最少的桶（更严格），用于响应头展示。
            primary = min(
                (decision for _, _, decision in candidates),
                key=lambda item: item.remaining,
            )
            return primary


_limiter = SlidingWindowRateLimiter()


def get_rate_limiter() -> SlidingWindowRateLimiter:
    return _limiter


def reset_rate_limiter() -> None:
    _limiter.reset()


class RateLimitMiddleware:
    """纯 ASGI 通用限流中间件。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        method = str(scope.get("method") or "GET").upper()
        path = str(scope.get("path") or "")
        try:
            identity = _identity_from_scope(scope, settings)
            decision = _limiter.check_and_consume(identity, method, path, settings)
        except Exception:
            # 限流内部异常不应阻断正常业务请求。
            logger.exception("限流检查异常，已放行请求")
            await self.app(scope, receive, send)
            return

        if not decision.allowed:
            body = json.dumps(
                {"detail": "请求过于频繁，请稍后再试"}, ensure_ascii=False
            ).encode("utf-8")
            headers: list[tuple[bytes, bytes]] = [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ]
            for key, value in decision.response_headers().items():
                headers.append((key.lower().encode("latin-1"), str(value).encode("latin-1")))
            await send({"type": "http.response.start", "status": 429, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return

        rate_headers = decision.headers()
        if not rate_headers:
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message.get("type") == "http.response.start":
                message = dict(message)
                existing = list(message.get("headers") or ())
                override = {key.lower().encode("latin-1") for key in rate_headers}
                existing = [
                    (key, value)
                    for key, value in existing
                    if key.lower() not in override
                ]
                for key, value in rate_headers.items():
                    existing.append(
                        (key.lower().encode("latin-1"), str(value).encode("latin-1"))
                    )
                message["headers"] = existing
            await send(message)

        await self.app(scope, receive, send_wrapper)
