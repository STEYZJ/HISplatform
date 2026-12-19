from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import ApiToken, Dataset, Run, User, UserSession, utcnow
from ..services.agent.llm_config import decrypt_api_key, encrypt_api_key
from ..services.audit import record_auth_event
from ..services.notifications import validate_webhook_url
from ..services.auth import (
    ROLES,
    check_login_allowed,
    clear_login_failures,
    create_session,
    current_user,
    generate_api_token,
    hash_password,
    normalize_token_scopes,
    record_login_failure,
    require_admin,
    require_user,
    user_payload,
    verify_password,
)
from ..services.mfa import (
    build_otpauth_url,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    verify_and_consume_recovery_code,
    verify_totp,
)
from ..services.oidc import (
    OIDC_STATE_COOKIE,
    STATE_TTL_SECONDS,
    OidcError,
    build_authorization_url,
    build_oidc_error_url,
    exchange_code,
    oidc_config_ready,
    pkce_code_verifier,
    resolve_oidc_user,
    seal_state,
    unseal_state,
    verify_id_token,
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
    mfa_code: str = Field(default="", max_length=64)
    recovery_code: str = Field(default="", max_length=64)


class MfaEnablePayload(BaseModel):
    code: str = Field(default="", max_length=64)


class MfaDisablePayload(BaseModel):
    password: str = Field(max_length=256)
    code: str = Field(default="", max_length=64)
    recovery_code: str = Field(default="", max_length=64)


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


class TokenCreatePayload(BaseModel):
    name: str = ""
    expires_days: int | None = None
    scopes: list[str] | str | None = None


class NotificationSettingsPayload(BaseModel):
    webhook_url: str | None = None
    email: str | None = None
    on_success: bool | None = None
    on_failure: bool | None = None


_EMAIL_PATTERN = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)


def _require_enabled_user(user, session: Session) -> User:
    if get_settings().auth_disabled or getattr(user, "id", None) is None:
        raise HTTPException(400, "认证已禁用")
    record = session.get(User, user.id)
    if record is None:
        raise HTTPException(404, "用户不存在")
    return record


def _iso_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _token_payload(record: ApiToken) -> dict:
    return {
        "id": record.id,
        "name": record.name or "",
        "token_prefix": record.token_prefix or "",
        "scopes": record.scopes or "read,write",
        "expires_at": _iso_datetime(record.expires_at),
        "last_used_at": _iso_datetime(record.last_used_at),
        "revoked_at": _iso_datetime(record.revoked_at),
        "created_at": _iso_datetime(record.created_at),
    }


def _clean_token_name(name: str) -> str:
    cleaned = "".join(ch for ch in (name or "") if ch.isprintable()).strip()
    cleaned = cleaned[:128].strip()
    return cleaned or "API Token"


def _validate_webhook_url(value: str | None) -> str:
    try:
        return validate_webhook_url(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _validate_notification_email(value: str | None) -> str:
    if value is None:
        return ""
    text = value.strip()
    if not text:
        return ""
    if len(text) > 255:
        raise HTTPException(400, "邮箱地址长度不能超过 255 个字符")
    if any(ch.isspace() for ch in text) or not _EMAIL_PATTERN.match(text):
        raise HTTPException(400, "邮箱地址格式无效")
    return text


def _notification_payload(record: User) -> dict:
    return {
        "webhook_url": record.notify_webhook_url or "",
        "email": record.notify_email or "",
        "on_success": bool(record.notify_on_success),
        "on_failure": bool(record.notify_on_failure),
    }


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


def _request_session_hash(request: Request | None) -> str:
    if request is None:
        return ""
    settings = get_settings()
    token = request.cookies.get(settings.auth_cookie_name)
    if not token:
        authorization = request.headers.get("authorization") or ""
        if authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
    if not token:
        return ""
    return hashlib.sha256(token.encode()).hexdigest()


def _revoke_user_sessions(
    session: Session,
    user_id: int,
    *,
    keep_hash: str = "",
) -> None:
    statement = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_hash:
        statement = statement.where(UserSession.token_hash != keep_hash)
    session.execute(statement)


def _oidc_status_payload() -> dict:
    settings = get_settings()
    return {
        "enabled": oidc_config_ready(settings),
        "provider_name": settings.oidc_provider_name,
        "login_url": "/api/auth/oidc/login",
    }


def _local_admin_payload() -> dict:
    return {
        "id": None,
        "username": "local",
        "display_name": "本地用户",
        "role": "admin",
        "is_active": True,
        "email": "",
        "mfa_enabled": False,
    }


def _active_user_record(user, session: Session) -> User:
    if getattr(user, "id", None) is None:
        raise HTTPException(400, "认证已禁用")
    record = session.get(User, user.id)
    if record is None:
        raise HTTPException(404, "用户不存在")
    return record


def _clear_oidc_state_cookie(response: Response, settings=None) -> None:
    settings = settings or get_settings()
    response.delete_cookie(
        OIDC_STATE_COOKIE,
        path="/api/auth/oidc",
        secure=settings.auth_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _oidc_error_redirect(message: str, settings=None) -> RedirectResponse:
    response = RedirectResponse(build_oidc_error_url(message), status_code=302)
    _clear_oidc_state_cookie(response, settings)
    return response


@router.get("/auth/status")
def auth_status(request: Request, session: Session = Depends(get_db)):
    settings = get_settings()
    if settings.auth_disabled:
        return {
            "setup_required": False,
            "authenticated": True,
            "user": _local_admin_payload(),
            "password_hint": PASSWORD_HINT,
            "oidc": _oidc_status_payload(),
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
        "oidc": _oidc_status_payload(),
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
    if bool(getattr(user, "mfa_enabled", False)):
        mfa_code = payload.mfa_code.strip()
        recovery_code = payload.recovery_code.strip()
        if not mfa_code and not recovery_code:
            raise HTTPException(
                401,
                "需要双因素验证码",
                headers={"X-MFA-Required": "1"},
            )
        mfa_ok = False
        secret = ""
        try:
            secret = decrypt_api_key(user.mfa_secret_encrypted)
        except ValueError:
            secret = ""
        if mfa_code and secret and verify_totp(secret, mfa_code):
            mfa_ok = True
        if not mfa_ok:
            candidates = []
            if recovery_code:
                candidates.append(recovery_code)
            if mfa_code and mfa_code not in candidates:
                candidates.append(mfa_code)
            for candidate in candidates:
                passed, updated = verify_and_consume_recovery_code(
                    user.mfa_recovery_codes, candidate
                )
                if passed:
                    user.mfa_recovery_codes = updated
                    mfa_ok = True
                    break
        if not mfa_ok:
            record_login_failure(ip, username)
            record_auth_event(
                request,
                kind="login_failed",
                actor_username=username,
                status_code=401,
                detail="双因素验证码错误",
            )
            raise HTTPException(401, "双因素验证码错误")
    clear_login_failures(ip, username)
    token = create_session(session, user)
    session.commit()
    record_auth_event(request, kind="login", actor=user, status_code=200)
    _set_cookie(response, token)
    return {"user": user_payload(user)}


@router.post("/auth/mfa/setup")
def mfa_setup(user=Depends(require_user), session: Session = Depends(get_db)):
    settings = get_settings()
    if settings.auth_disabled:
        raise HTTPException(400, "认证已禁用")
    record = _active_user_record(user, session)
    if record.mfa_enabled:
        raise HTTPException(409, "已启用双因素认证")
    secret = generate_totp_secret()
    try:
        record.mfa_secret_encrypted = encrypt_api_key(secret)
    except ValueError as exc:
        raise HTTPException(500, "无法保存双因素密钥") from exc
    record.mfa_recovery_codes = "[]"
    session.commit()
    issuer = settings.mfa_issuer or "HISplatform"
    return {
        "secret": secret,
        "otpauth_url": build_otpauth_url(secret, record.username, issuer),
        "issuer": issuer,
        "account": record.username,
    }


@router.post("/auth/mfa/enable")
def mfa_enable(
    payload: MfaEnablePayload,
    request: Request,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    if get_settings().auth_disabled:
        raise HTTPException(400, "认证已禁用")
    record = _active_user_record(user, session)
    if record.mfa_enabled:
        raise HTTPException(409, "已启用双因素认证")
    if not record.mfa_secret_encrypted:
        raise HTTPException(400, "请先设置双因素认证")
    try:
        secret = decrypt_api_key(record.mfa_secret_encrypted)
    except ValueError as exc:
        raise HTTPException(400, "双因素密钥无效，请重新设置") from exc
    if not verify_totp(secret, payload.code):
        raise HTTPException(400, "验证码错误")
    recovery_codes = generate_recovery_codes(8)
    record.mfa_enabled = True
    record.mfa_recovery_codes = json.dumps(
        [hash_recovery_code(code) for code in recovery_codes], ensure_ascii=False
    )
    _revoke_user_sessions(session, record.id, keep_hash=_request_session_hash(request))
    session.commit()
    return {
        "ok": True,
        "recovery_codes": recovery_codes,
        "mfa_enabled": True,
    }


@router.post("/auth/mfa/disable")
def mfa_disable(
    payload: MfaDisablePayload,
    request: Request,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    if get_settings().auth_disabled:
        raise HTTPException(400, "认证已禁用")
    record = _active_user_record(user, session)
    if not verify_password(payload.password, record.password_hash):
        raise HTTPException(400, "密码错误")
    if record.mfa_enabled:
        totp_input = payload.code.strip()
        recovery_input = payload.recovery_code.strip()
        if not totp_input and not recovery_input:
            raise HTTPException(400, "需要双因素验证码")
        verified = False
        if totp_input:
            try:
                secret = decrypt_api_key(record.mfa_secret_encrypted)
            except ValueError:
                secret = ""
            if secret and verify_totp(secret, totp_input):
                verified = True
        if not verified:
            candidates = []
            if recovery_input:
                candidates.append(recovery_input)
            if totp_input and totp_input not in candidates:
                candidates.append(totp_input)
            for candidate in candidates:
                passed, updated = verify_and_consume_recovery_code(
                    record.mfa_recovery_codes, candidate
                )
                if passed:
                    record.mfa_recovery_codes = updated
                    verified = True
                    break
        if not verified:
            raise HTTPException(400, "双因素验证码错误")
    record.mfa_enabled = False
    record.mfa_secret_encrypted = ""
    record.mfa_recovery_codes = "[]"
    _revoke_user_sessions(session, record.id, keep_hash=_request_session_hash(request))
    session.commit()
    return {"ok": True, "mfa_enabled": False}


@router.get("/auth/oidc/status")
def oidc_status():
    return _oidc_status_payload()


@router.get("/auth/oidc/login")
def oidc_login():
    settings = get_settings()
    if not oidc_config_ready(settings):
        return JSONResponse({"detail": "未启用 OIDC 单点登录"}, status_code=400)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = pkce_code_verifier()
    try:
        authorization_url = build_authorization_url(
            settings, state, nonce, code_verifier
        )
        sealed_state = seal_state(
            {"state": state, "nonce": nonce, "code_verifier": code_verifier}
        )
    except OidcError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=502)
    response = RedirectResponse(authorization_url, status_code=302)
    response.set_cookie(
        OIDC_STATE_COOKIE,
        sealed_state,
        max_age=STATE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/api/auth/oidc",
    )
    return response


@router.get("/auth/oidc/callback")
def oidc_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    session: Session = Depends(get_db),
):
    settings = get_settings()
    if error:
        message = (error_description or error or "单点登录失败").strip()
        return _oidc_error_redirect(message, settings)
    if not oidc_config_ready(settings):
        return _oidc_error_redirect("未启用 OIDC 单点登录", settings)
    raw_state = request.cookies.get(OIDC_STATE_COOKIE)
    if not raw_state:
        return _oidc_error_redirect("登录状态无效，请重新登录", settings)
    try:
        stored = unseal_state(raw_state)
    except OidcError as exc:
        return _oidc_error_redirect(str(exc), settings)
    expected_state = str(stored.get("state") or "")
    if not state or not expected_state or not hmac.compare_digest(state, expected_state):
        return _oidc_error_redirect("登录状态校验失败，请重试", settings)
    nonce = str(stored.get("nonce") or "")
    code_verifier = str(stored.get("code_verifier") or "")
    if not nonce or not code_verifier:
        return _oidc_error_redirect("登录状态无效，请重新登录", settings)
    if not code.strip():
        return _oidc_error_redirect("缺少授权码", settings)
    try:
        token_response = exchange_code(settings, code, code_verifier)
        claims = verify_id_token(
            settings, str(token_response.get("id_token") or ""), nonce=nonce
        )
        user, _created = resolve_oidc_user(session, settings, claims)
    except OidcError as exc:
        session.rollback()
        return _oidc_error_redirect(str(exc), settings)
    try:
        token = create_session(session, user)
        session.commit()
    except Exception:  # noqa: BLE001 - 数据库异常统一回滚并跳转错误页
        session.rollback()
        return _oidc_error_redirect("创建登录会话失败，请稍后重试", settings)
    record_auth_event(request, kind="login", actor=user, status_code=200, detail="oidc")
    response = RedirectResponse("/", status_code=302)
    _set_cookie(response, token)
    _clear_oidc_state_cookie(response, settings)
    return response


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
        return {"user": _local_admin_payload()}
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
def patch_me(
    payload: MePatchPayload,
    request: Request,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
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
        _revoke_user_sessions(
            session, record.id, keep_hash=_request_session_hash(request)
        )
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
def patch_user(
    user_id: int,
    payload: UserPatchPayload,
    request: Request,
    user=Depends(require_admin),
    session: Session = Depends(get_db),
):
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
        keep_hash = (
            _request_session_hash(request)
            if getattr(user, "id", None) == record.id
            else ""
        )
        _revoke_user_sessions(session, record.id, keep_hash=keep_hash)
    session.commit()
    return {"user": user_payload(record)}


@router.get("/auth/tokens")
def list_api_tokens(user=Depends(require_user), session: Session = Depends(get_db)):
    record = _require_enabled_user(user, session)
    tokens = session.scalars(
        select(ApiToken)
        .where(ApiToken.user_id == record.id)
        .order_by(ApiToken.id.desc())
    ).all()
    return {"items": [_token_payload(item) for item in tokens]}


@router.post("/auth/tokens", status_code=201)
def create_api_token(
    payload: TokenCreatePayload,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    record = _require_enabled_user(user, session)
    expires_days = payload.expires_days
    if expires_days is not None:
        if isinstance(expires_days, bool) or not 1 <= int(expires_days) <= 3650:
            raise HTTPException(400, "expires_days 必须在 1 到 3650 之间")
    try:
        scopes = normalize_token_scopes(payload.scopes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    plain_token, token_hash, token_prefix = generate_api_token()
    now = utcnow()
    expires_at = (
        now + timedelta(days=int(expires_days)) if expires_days is not None else None
    )
    token_record = ApiToken(
        user_id=record.id,
        name=_clean_token_name(payload.name),
        token_prefix=token_prefix,
        token_hash=token_hash,
        scopes=scopes,
        expires_at=expires_at,
        created_at=now,
    )
    session.add(token_record)
    session.commit()
    session.refresh(token_record)
    # Only this response ever contains the plaintext token.
    return {"token": plain_token, "item": _token_payload(token_record)}


@router.delete("/auth/tokens/{token_id}")
def revoke_api_token(
    token_id: int,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    record = _require_enabled_user(user, session)
    token_record = session.get(ApiToken, token_id)
    if token_record is None or token_record.user_id != record.id:
        raise HTTPException(404, "Token 不存在")
    if token_record.revoked_at is None:
        token_record.revoked_at = utcnow()
        session.commit()
    return {"ok": True}


@router.get("/auth/notifications")
def get_notification_settings(
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    record = _require_enabled_user(user, session)
    return _notification_payload(record)


@router.put("/auth/notifications")
def update_notification_settings(
    payload: NotificationSettingsPayload,
    user=Depends(require_user),
    session: Session = Depends(get_db),
):
    record = _require_enabled_user(user, session)
    fields_set = set(payload.model_fields_set)
    if "webhook_url" in fields_set:
        record.notify_webhook_url = _validate_webhook_url(payload.webhook_url)
    if "email" in fields_set:
        record.notify_email = _validate_notification_email(payload.email)
    if "on_success" in fields_set and payload.on_success is not None:
        record.notify_on_success = bool(payload.on_success)
    if "on_failure" in fields_set and payload.on_failure is not None:
        record.notify_on_failure = bool(payload.on_failure)
    session.commit()
    return _notification_payload(record)
