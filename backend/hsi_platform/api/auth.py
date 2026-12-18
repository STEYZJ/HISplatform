from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Dataset, Run, User, UserSession, utcnow
from ..services.audit import record_auth_event
from ..services.auth import (
    ROLES,
    check_login_allowed,
    clear_login_failures,
    create_session,
    current_user,
    hash_password,
    record_login_failure,
    require_admin,
    require_user,
    user_payload,
    verify_password,
)
from ..services.quotas import user_quota_payload

router = APIRouter(prefix="/api", tags=["auth"])

PASSWORD_HINT = "密码至少 8 位，建议 12 位以上并混合大小写字母、数字和符号"


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


class SetupPayload(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(default="", max_length=128)
    password: str = Field(min_length=8, max_length=256)


class LoginPayload(BaseModel):
    username: str = Field(max_length=128)
    password: str = Field(max_length=256)


class UserCreatePayload(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(default="", max_length=128)
    password: str = Field(min_length=8, max_length=256)
    role: str = "researcher"


class UserPatchPayload(BaseModel):
    display_name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=256)


class MePatchPayload(BaseModel):
    display_name: str | None = None
    current_password: str | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=256)


def _set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        settings.auth_cookie_name,
        token,
        max_age=settings.auth_session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/",
    )


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(get_settings().auth_cookie_name, path="/")


def _client_user(request: Request, session: Session) -> User | None:
    return current_user(request, session)


@router.get("/auth/status")
def auth_status(request: Request, session: Session = Depends(get_db)):
    settings = get_settings()
    if settings.auth_disabled:
        return {
            "setup_required": False,
            "authenticated": True,
            "user": {"id": None, "username": "local", "display_name": "本地用户", "role": "admin", "is_active": True},
            "password_hint": PASSWORD_HINT,
        }
    setup_required = int(session.scalar(select(func.count(User.id))) or 0) == 0
    user = _client_user(request, session)
    if user is not None:
        session.commit()
    return {
        "setup_required": setup_required,
        "authenticated": user is not None,
        "user": user_payload(user) if user is not None else None,
        "password_hint": PASSWORD_HINT,
    }


@router.post("/auth/setup")
def setup(payload: SetupPayload, request: Request, response: Response, session: Session = Depends(get_db)):
    if get_settings().auth_disabled:
        raise HTTPException(400, "认证已禁用")
    if int(session.scalar(select(func.count(User.id))) or 0) > 0:
        raise HTTPException(409, "平台已初始化，请直接登录")
    username = payload.username.strip()
    if not username:
        raise HTTPException(400, "用户名不能为空")
    user = User(
        username=username,
        display_name=payload.display_name.strip() or username,
        password_hash=hash_password(payload.password),
        role="admin",
        is_active=True,
    )
    session.add(user)
    session.flush()
    token = create_session(session, user)
    session.commit()
    record_auth_event(request, kind="setup", actor=user, status_code=200)
    _set_cookie(response, token)
    return {"user": user_payload(user)}


@router.post("/auth/login")
def login(payload: LoginPayload, request: Request, response: Response, session: Session = Depends(get_db)):
    if get_settings().auth_disabled:
        return {"user": {"id": None, "username": "local", "display_name": "本地用户", "role": "admin", "is_active": True}}
    ip = _client_ip(request)
    username = payload.username.strip()
    retry_after = check_login_allowed(ip, username)
    if retry_after > 0:
        record_auth_event(
            request,
            kind="login_blocked",
            actor_username=username,
            status_code=429,
            detail="登录尝试过于频繁",
        )
        raise HTTPException(
            429,
            "登录尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(retry_after)},
        )
    user = session.scalar(select(User).where(func.lower(User.username) == username.lower()))
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        record_login_failure(ip, username)
        record_auth_event(
            request,
            kind="login_failed",
            actor_username=username,
            status_code=401,
            detail="用户名或密码错误",
        )
        raise HTTPException(401, "用户名或密码错误")
    clear_login_failures(ip, username)
    token = create_session(session, user)
    session.commit()
    record_auth_event(request, kind="login", actor=user, status_code=200)
    _set_cookie(response, token)
    return {"user": user_payload(user)}


@router.post("/auth/logout")
def logout(request: Request, response: Response, session: Session = Depends(get_db)):
    token = request.cookies.get(get_settings().auth_cookie_name)
    actor = None
    if token:
        record = session.scalar(
            select(UserSession).where(UserSession.token_hash == hashlib.sha256(token.encode()).hexdigest())
        )
        if record is not None:
            actor = session.get(User, record.user_id)
            session.delete(record)
            session.commit()
    record_auth_event(request, kind="logout", actor=actor, status_code=200)
    _clear_cookie(response)
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request, user=Depends(require_user), session: Session = Depends(get_db)):
    if getattr(user, "id", None) is None:
        return {"user": {"id": None, "username": "local", "display_name": "本地用户", "role": "admin", "is_active": True}}
    return {"user": user_payload(user)}


@router.get("/auth/quota")
def my_quota(
    user_id: int | None = None,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    """Return the current user's storage usage; admins may query another user."""
    target = user
    if user_id is not None and getattr(user, "role", "") == "admin":
        record = session.get(User, user_id)
        if record is None:
            raise HTTPException(404, "用户不存在")
        target = record
    return user_quota_payload(session, target)


@router.patch("/auth/me")
def patch_me(payload: MePatchPayload, user=Depends(require_user), session: Session = Depends(get_db)):
    if getattr(user, "id", None) is None:
        raise HTTPException(400, "认证已禁用")
    record = session.get(User, user.id)
    if record is None:
        raise HTTPException(404, "用户不存在")
    if payload.display_name is not None:
        record.display_name = payload.display_name.strip() or record.username
    if payload.new_password:
        if not payload.current_password or not verify_password(payload.current_password, record.password_hash):
            raise HTTPException(400, "当前密码不正确")
        record.password_hash = hash_password(payload.new_password)
    session.commit()
    return {"user": user_payload(record)}


@router.get("/auth/team")
def team(user=Depends(require_user), session: Session = Depends(get_db)):
    users = session.scalars(select(User).where(User.is_active.is_(True)).order_by(User.username)).all()
    return {"users": [user_payload(item) for item in users]}


@router.get("/users")
def list_users(user=Depends(require_admin), session: Session = Depends(get_db)):
    users = session.scalars(select(User).order_by(User.username)).all()
    items = []
    for item in users:
        payload = user_payload(item)
        payload["run_count"] = int(session.scalar(select(func.count(Run.id)).where(Run.owner_id == item.id)) or 0)
        payload["dataset_count"] = int(session.scalar(select(func.count(Dataset.id)).where(Dataset.owner_id == item.id)) or 0)
        items.append(payload)
    return {"items": items}


@router.post("/users")
def create_user(payload: UserCreatePayload, user=Depends(require_admin), session: Session = Depends(get_db)):
    role = payload.role if payload.role in ROLES else "researcher"
    username = payload.username.strip()
    if session.scalar(select(User).where(func.lower(User.username) == username.lower())):
        raise HTTPException(409, "用户名已存在")
    record = User(
        username=username,
        display_name=payload.display_name.strip() or username,
        password_hash=hash_password(payload.password),
        role=role,
        is_active=True,
    )
    session.add(record)
    session.commit()
    return {"user": user_payload(record)}


@router.patch("/users/{user_id}")
def patch_user(user_id: int, payload: UserPatchPayload, user=Depends(require_admin), session: Session = Depends(get_db)):
    record = session.get(User, user_id)
    if record is None:
        raise HTTPException(404, "用户不存在")
    if payload.role is not None:
        if payload.role not in ROLES:
            raise HTTPException(400, "无效角色")
        if record.role == "admin" and payload.role != "admin":
            active_admins = int(session.scalar(
                select(func.count(User.id)).where(User.role == "admin", User.is_active.is_(True))
            ) or 0)
            if active_admins <= 1:
                raise HTTPException(400, "至少保留一个管理员")
        record.role = payload.role
    if payload.is_active is not None:
        if not payload.is_active and record.role == "admin":
            active_admins = int(session.scalar(
                select(func.count(User.id)).where(User.role == "admin", User.is_active.is_(True))
            ) or 0)
            if active_admins <= 1:
                raise HTTPException(400, "至少保留一个管理员")
        record.is_active = payload.is_active
    if payload.display_name is not None:
        record.display_name = payload.display_name.strip() or record.username
    if payload.password:
        record.password_hash = hash_password(payload.password)
    session.commit()
    return {"user": user_payload(record)}
