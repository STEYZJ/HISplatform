from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import User, UserSession, utcnow

ROLES = ("admin", "researcher", "viewer")
PASSWORD_ITERATIONS = 200_000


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
    token = request.cookies.get(settings.auth_cookie_name)
    if token:
        return token
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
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
    record.last_seen_at = utcnow()
    # Commit before the endpoint runs so this short write does not keep the
    # SQLite writer lock for the whole request (the audit middleware may need
    # to write after the response is produced).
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
        "created_at": user.created_at.isoformat() if getattr(user, "created_at", None) else None,
        "last_login_at": user.last_login_at.isoformat() if getattr(user, "last_login_at", None) else None,
    }
