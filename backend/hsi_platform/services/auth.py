from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import ApiToken, User, UserSession, utcnow

ROLES = ("admin", "researcher", "viewer")
PASSWORD_ITERATIONS = 200_000
API_TOKEN_PREFIX = "hsi_pat_"
API_TOKEN_PREFIX_LENGTH = 16
API_TOKEN_LAST_USED_THROTTLE_SECONDS = 60
TOKEN_SCOPE_READ = "read"
TOKEN_SCOPE_WRITE = "write"
TOKEN_SCOPE_AGENT = "agent"
VALID_TOKEN_SCOPES = (TOKEN_SCOPE_READ, TOKEN_SCOPE_WRITE, TOKEN_SCOPE_AGENT)
DEFAULT_TOKEN_SCOPES = (TOKEN_SCOPE_READ, TOKEN_SCOPE_WRITE)


def parse_token_scopes(value: str | list[str] | tuple[str, ...] | set[str] | None) -> set[str]:
    """Parse the persisted/comma-separated or submitted scope list."""
    if value is None:
        return set()
    if isinstance(value, str):
        raw_items = value.split(",")
    else:
        raw_items = list(value)
    scopes: set[str] = set()
    for item in raw_items:
        text = str(item or "").strip().lower()
        if text:
            scopes.add(text)
    return scopes


def normalize_token_scopes(
    value: str | list[str] | tuple[str, ...] | set[str] | None,
) -> str:
    """Validate and canonicalize token scopes for storage."""
    if value is None:
        return ",".join(DEFAULT_TOKEN_SCOPES)
    if isinstance(value, str):
        raw_items = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        raw_items = list(value)
    else:
        raise ValueError("scopes 必须是权限字符串或数组")
    scopes = parse_token_scopes(raw_items)
    if not scopes:
        raise ValueError("至少需要选择一个 API Token 权限")
    unknown = sorted(scopes - set(VALID_TOKEN_SCOPES))
    if unknown:
        raise ValueError(
            "无效的 API Token 权限: " + ", ".join(unknown)
            + "（可用: " + ", ".join(VALID_TOKEN_SCOPES) + "）"
        )
    return ",".join(scope for scope in VALID_TOKEN_SCOPES if scope in scopes)


def _resolve_api_token(
    session: Session, token: str, *, touch_last_used: bool = True
) -> tuple[User, ApiToken] | None:
    if not token or not token.startswith(API_TOKEN_PREFIX):
        return None
    record = session.scalar(
        select(ApiToken).where(ApiToken.token_hash == token_digest(token))
    )
    if record is None or record.revoked_at is not None:
        return None
    now = datetime.now(timezone.utc)
    if record.expires_at is not None and _as_utc(record.expires_at) <= now:
        return None
    user = session.get(User, record.user_id)
    if user is None or not user.is_active:
        return None
    if touch_last_used:
        last_used = record.last_used_at
        should_update = last_used is None
        if last_used is not None:
            should_update = (
                (now - _as_utc(last_used)).total_seconds()
                > API_TOKEN_LAST_USED_THROTTLE_SECONDS
            )
        if should_update:
            record.last_used_at = now
            session.commit()
    return user, record


def token_digest(token: str) -> str:
    """SHA-256 hex digest for API tokens / session cookies."""
    return hashlib.sha256(token.encode()).hexdigest()


def generate_api_token() -> tuple[str, str, str]:
    """Return ``(plain_token, token_hash, token_prefix)``.

    The plain token must be shown to the user once and never persisted or
    logged; only the digest and display prefix are stored.
    """
    token = f"{API_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    token_prefix = token[:API_TOKEN_PREFIX_LENGTH]
    return token, token_digest(token), token_prefix


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def authenticate_api_token(
    session: Session, token: str, *, touch_last_used: bool = True
) -> User | None:
    """Resolve a personal API token to an active user, or ``None``.

    Only active, unexpired and non-revoked tokens are accepted.  Updating
    ``last_used_at`` is throttled to avoid a write on every request (SQLite
    is single-writer).
    """
    resolved = _resolve_api_token(session, token, touch_last_used=touch_last_used)
    return resolved[0] if resolved else None


def _now() -> float:
    """Monotonic clock for the login limiter (isolated for tests)."""
    return time.monotonic()


@dataclass
class _LimiterEntry:
    failures: deque[float] = field(default_factory=deque)
    locked_until: float = 0.0


DEFAULT_LOGIN_LIMITER_MAX_ENTRIES = 10_000


class LoginRateLimiter:
    """Thread-safe in-memory sliding-window login failure limiter.

    Three independent buckets are tracked:
      * ``(ip, username)`` -- per-account/per-source failures
        (``login_max_failures``);
      * ``username`` across all IPs (``login_username_max_failures``) to stop
        attackers from rotating source IPs;
      * ``ip`` across all usernames (``login_ip_max_failures``) to stop
        password spraying and username enumeration.

    Each table has a hard capacity. Capacity pressure never evicts entries
    with live failures or an active lockout: only truly expired entries are
    purged, and when a table remains full new keys are simply not inserted.
    Existing keys keep being checked and updated, so a flood of fresh
    usernames cannot reset a target's counter or lockout.
    """

    _PURGE_INTERVAL_OPERATIONS = 256
    _FULL_PURGE_COOLDOWN_OPERATIONS = 64

    def __init__(self, max_entries: int = DEFAULT_LOGIN_LIMITER_MAX_ENTRIES) -> None:
        self._lock = threading.Lock()
        # Kept as the (ip, username) table for backwards compatibility.
        self._entries: dict[tuple[str, str], _LimiterEntry] = {}
        self._username_entries: dict[str, _LimiterEntry] = {}
        self._ip_entries: dict[str, _LimiterEntry] = {}
        self._max_entries = max(1, int(max_entries))
        self._operations = 0
        self._last_purge_operation = 0

    @staticmethod
    def _key(ip: str, username: str) -> tuple[str, str]:
        return ((ip or "").strip(), (username or "").strip().lower())

    @staticmethod
    def _username_key(username: str) -> str:
        return (username or "").strip().lower()

    @staticmethod
    def _ip_key(ip: str) -> str:
        return (ip or "").strip()

    def _bucket_targets(self, ip: str, username: str, settings) -> tuple[
        tuple[dict, object, int], ...
    ]:
        return (
            (self._entries, self._key(ip, username), int(settings.login_max_failures)),
            (
                self._username_entries,
                self._username_key(username),
                int(getattr(settings, "login_username_max_failures", 5)),
            ),
            (
                self._ip_entries,
                self._ip_key(ip),
                int(getattr(settings, "login_ip_max_failures", 20)),
            ),
        )

    @staticmethod
    def _prune_entry(entry: _LimiterEntry, now: float, window_seconds: float) -> None:
        while entry.failures and now - entry.failures[0] > window_seconds:
            entry.failures.popleft()

    @classmethod
    def _purge_table_locked(cls, table: dict, now: float, window_seconds: float) -> None:
        stale_keys = []
        for key, entry in table.items():
            if entry.locked_until > now:
                continue
            if entry.locked_until and entry.locked_until <= now:
                # Lockout expired: start from a clean slate.
                entry.locked_until = 0.0
                entry.failures.clear()
            cls._prune_entry(entry, now, window_seconds)
            if not entry.failures:
                stale_keys.append(key)
        for key in stale_keys:
            table.pop(key, None)

    def _purge_stale_locked(self, now: float, window_seconds: float) -> None:
        """Remove only truly expired entries; always keep live failures/locks."""
        for table in (self._entries, self._username_entries, self._ip_entries):
            self._purge_table_locked(table, now, window_seconds)

    def check_allowed(self, ip: str, username: str) -> int:
        settings = get_settings()
        if int(settings.login_max_failures) <= 0:
            return 0
        window_seconds = max(0, int(settings.login_failure_window_minutes)) * 60
        now = _now()
        remaining = 0
        with self._lock:
            for table, key, threshold in self._bucket_targets(ip, username, settings):
                if threshold <= 0:
                    continue
                entry = table.get(key)
                if entry is None:
                    continue
                if entry.locked_until > now:
                    remaining = max(
                        remaining, max(1, int(math.ceil(entry.locked_until - now)))
                    )
                    continue
                if entry.locked_until:
                    # Lockout expired: start a clean slate.
                    table.pop(key, None)
                    continue
                self._prune_entry(entry, now, window_seconds)
                if not entry.failures:
                    table.pop(key, None)
        return remaining

    def record_failure(self, ip: str, username: str) -> None:
        settings = get_settings()
        if int(settings.login_max_failures) <= 0:
            return
        window_seconds = max(0, int(settings.login_failure_window_minutes)) * 60
        lockout_seconds = max(0, int(settings.login_lockout_minutes)) * 60
        now = _now()
        targets = [
            target
            for target in self._bucket_targets(ip, username, settings)
            if target[2] > 0
        ]
        if not targets:
            return
        with self._lock:
            self._operations += 1
            if (
                self._operations % self._PURGE_INTERVAL_OPERATIONS == 0
                and len(self._entries)
                + len(self._username_entries)
                + len(self._ip_entries)
                > 32
            ):
                self._purge_stale_locked(now, window_seconds)
                self._last_purge_operation = self._operations
            for table, key, threshold in targets:
                entry = table.get(key)
                if entry is None:
                    if len(table) >= self._max_entries:
                        if (
                            self._operations - self._last_purge_operation
                            >= self._FULL_PURGE_COOLDOWN_OPERATIONS
                        ):
                            self._purge_table_locked(table, now, window_seconds)
                            self._last_purge_operation = self._operations
                        if len(table) >= self._max_entries:
                            # Table is full of live entries; refuse the new key
                            # instead of dropping another target's history.
                            continue
                    entry = _LimiterEntry()
                    table[key] = entry
                if entry.locked_until and entry.locked_until <= now:
                    entry.locked_until = 0.0
                    entry.failures.clear()
                self._prune_entry(entry, now, window_seconds)
                entry.failures.append(now)
                if len(entry.failures) >= threshold:
                    entry.locked_until = now + lockout_seconds
                    entry.failures.clear()

    def clear(self, ip: str, username: str) -> None:
        key = self._key(ip, username)
        with self._lock:
            self._entries.pop(key, None)
            # A successful login proves ownership of this username, so reset
            # both the (ip, username) and cross-IP username buckets. The IP
            # bucket is intentionally kept: it guards against password
            # spraying across accounts and must not be resettable by an
            # attacker's own valid account behind a shared NAT.
            self._username_entries.pop(self._username_key(username), None)

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
            self._username_entries.clear()
            self._ip_entries.clear()
            self._operations = 0
            self._last_purge_operation = 0


_login_limiter = LoginRateLimiter()


def check_login_allowed(ip: str, username: str) -> int:
    """Return remaining lockout seconds, or 0 when the attempt is allowed."""
    return _login_limiter.check_allowed(ip, username)


def record_login_failure(ip: str, username: str) -> None:
    _login_limiter.record_failure(ip, username)


def clear_login_failures(ip: str, username: str) -> None:
    _login_limiter.clear(ip, username)


def reset_login_limiter() -> None:
    _login_limiter.reset()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, digest = encoded.split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    expected = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations)).hex()
    return hmac.compare_digest(expected, digest)


def create_session(session: Session, user: User) -> str:
    settings = get_settings()
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session.add(UserSession(
        user_id=user.id,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        created_at=now,
        expires_at=now + timedelta(days=settings.auth_session_days),
        last_seen_at=now,
    ))
    user.last_login_at = now
    session.flush()
    return token


def _token_from_request(request: Request) -> str | None:
    settings = get_settings()
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        bearer = header[7:].strip()
        if bearer:
            return bearer
    token = request.cookies.get(settings.auth_cookie_name)
    if token:
        return token
    return None


def current_user(request: Request, session: Session) -> User | None:
    settings = get_settings()
    if settings.auth_disabled:
        return None
    token = _token_from_request(request)
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    record = session.scalar(
        select(UserSession).where(UserSession.token_hash == token_hash)
    )
    if record is None:
        if token.startswith(API_TOKEN_PREFIX):
            resolved = _resolve_api_token(session, token)
            if resolved is None:
                return None
            user, token_record = resolved
            # End any open read transaction before the endpoint runs.
            session.commit()
            request.state.api_token_id = token_record.id
            request.state.api_token_scopes = parse_token_scopes(
                token_record.scopes or ",".join(DEFAULT_TOKEN_SCOPES)
            )
            return user
        return None
    now = datetime.now(timezone.utc)
    expires = record.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= now:
        session.delete(record)
        session.commit()
        return None
    user = session.get(User, record.user_id)
    if user is None or not user.is_active:
        return None
    last_seen = record.last_seen_at
    should_update = last_seen is None
    if last_seen is not None:
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        threshold = max(0, int(settings.last_seen_update_seconds))
        should_update = (now - last_seen).total_seconds() >= threshold
    if should_update:
        record.last_seen_at = now
    # Commit before the endpoint runs so this short write does not keep the
    # SQLite writer lock for the whole request (the audit middleware may need
    # to write after the response is produced). Even when last_seen is
    # throttled this ends the read transaction.
    session.commit()
    return user


def _local_admin() -> SimpleNamespace:
    return SimpleNamespace(
        id=None,
        username="local",
        display_name="本地用户",
        role="admin",
        is_active=True,
    )


def require_user(request: Request, session: Session = Depends(get_db)):
    settings = get_settings()
    if settings.auth_disabled:
        return _local_admin()
    user = current_user(request, session)
    if user is None:
        raise HTTPException(401, "请先登录")
    scopes = getattr(request.state, "api_token_scopes", None)
    if scopes is not None:
        path = str(request.url.path or "").rstrip("/") or "/"
        # The MCP endpoint handles tool-level read/write scope checks itself
        # (it accepts POST for both read and write tools) and requires the
        # dedicated "agent" scope.
        if path != "/api/mcp":
            required = (
                TOKEN_SCOPE_READ
                if request.method in {"GET", "HEAD", "OPTIONS"}
                else TOKEN_SCOPE_WRITE
            )
            if required not in scopes:
                raise HTTPException(403, f"API Token 缺少 {required} 权限")
    return user


def require_agent_scope(request: Request, user=Depends(require_user)):
    """Require a multi-user account and, for tokens, the ``agent`` scope."""
    if getattr(user, "id", None) is None:
        raise HTTPException(400, "请启用多用户认证账号以使用外部 Agent 接入")
    scopes = getattr(request.state, "api_token_scopes", None)
    if scopes is not None and TOKEN_SCOPE_AGENT not in scopes:
        raise HTTPException(403, "API Token 缺少 agent 权限")
    return user


def require_admin(user=Depends(require_user)):
    if getattr(user, "role", "") != "admin":
        raise HTTPException(403, "需要管理员权限")
    return user


def require_editor_for_write(request: Request, user=Depends(require_user)):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and getattr(user, "role", "") == "viewer":
        raise HTTPException(403, "只读用户不能修改平台数据")
    return user


def user_payload(user: User | SimpleNamespace) -> dict:
    return {
        "id": getattr(user, "id", None),
        "username": user.username,
        "display_name": getattr(user, "display_name", "") or user.username,
        "role": getattr(user, "role", "viewer"),
        "is_active": bool(getattr(user, "is_active", True)),
        "email": str(getattr(user, "email", "") or ""),
        "mfa_enabled": bool(getattr(user, "mfa_enabled", False)),
        "created_at": user.created_at.isoformat() if getattr(user, "created_at", None) else None,
        "last_login_at": user.last_login_at.isoformat() if getattr(user, "last_login_at", None) else None,
    }
