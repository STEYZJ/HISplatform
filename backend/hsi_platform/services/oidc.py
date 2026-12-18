"""OIDC 单点登录：发现文档、PKCE、令牌交换、ID Token 验证与用户解析。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import User
from .auth import ROLES, hash_password

OIDC_STATE_COOKIE = "hsi_oidc_state"
STATE_TTL_SECONDS = 600
_DISCOVERY_TTL_SECONDS = 300
_JWKS_TTL_SECONDS = 300
_HTTP_TIMEOUT_SECONDS = 10.0
_CLOCK_LEEWAY_SECONDS = 60

_CACHE_LOCK = threading.Lock()
_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_jwks_cache: dict[str, tuple[float, dict[str, Any]]] = {}

_ALGORITHMS = {
    "RS256": (hashes.SHA256, "RSA", None),
    "RS384": (hashes.SHA384, "RSA", None),
    "RS512": (hashes.SHA512, "RSA", None),
    "ES256": (hashes.SHA256, "EC", "P-256"),
    "ES384": (hashes.SHA384, "EC", "P-384"),
}


class OidcError(Exception):
    """OIDC 流程错误（消息面向最终用户，使用中文）。"""


def reset_oidc_cache() -> None:
    """清空发现文档与 JWKS 缓存（测试或多 Issuer 切换时使用）。"""
    with _CACHE_LOCK:
        _discovery_cache.clear()
        _jwks_cache.clear()


def oidc_config_ready(settings) -> bool:
    return bool(
        getattr(settings, "oidc_enabled", False)
        and str(getattr(settings, "oidc_issuer", "") or "").strip()
        and str(getattr(settings, "oidc_client_id", "") or "").strip()
        and str(getattr(settings, "oidc_client_secret", "") or "").strip()
        and str(getattr(settings, "oidc_redirect_uri", "") or "").strip()
    )


def _http_get_json(url: str, timeout: float = _HTTP_TIMEOUT_SECONDS) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            response = client.get(url, headers={"Accept": "application/json"})
    except Exception as exc:  # noqa: BLE001 - 网络错误统一转中文提示
        raise OidcError("无法连接 OIDC 提供方") from exc
    if getattr(response, "status_code", 0) >= 400:
        raise OidcError(f"OIDC 提供方返回错误（HTTP {response.status_code}）")
    try:
        data = response.json()
    except Exception as exc:  # noqa: BLE001
        raise OidcError("OIDC 提供方返回了无效的 JSON") from exc
    if not isinstance(data, dict):
        raise OidcError("OIDC 提供方返回格式无效")
    return data


def _http_post_form(
    url: str, data: dict[str, Any], timeout: float = _HTTP_TIMEOUT_SECONDS
) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.post(
                url,
                data=data,
                headers={"Accept": "application/json"},
            )
    except Exception as exc:  # noqa: BLE001
        raise OidcError("无法连接 OIDC 提供方") from exc
    status_code = int(getattr(response, "status_code", 0) or 0)
    try:
        payload = response.json()
    except Exception:
        payload = None
    if status_code >= 400:
        detail = ""
        if isinstance(payload, dict):
            error_text = payload.get("error_description") or payload.get("error")
            if isinstance(error_text, str):
                detail = error_text.strip()
        if detail:
            raise OidcError(f"OIDC 令牌交换失败：{detail}")
        raise OidcError(f"OIDC 令牌交换失败（HTTP {status_code}）")
    if not isinstance(payload, dict):
        raise OidcError("OIDC 令牌响应格式无效")
    return payload


def _normalize_issuer(value: str) -> str:
    return str(value or "").strip().rstrip("/")


def discover(settings) -> dict[str, Any]:
    issuer = _normalize_issuer(getattr(settings, "oidc_issuer", ""))
    if not issuer:
        raise OidcError("OIDC 未配置")
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _discovery_cache.get(issuer)
        if cached is not None and cached[0] > now:
            return dict(cached[1])
    url = f"{issuer}/.well-known/openid-configuration"
    data = _http_get_json(url)
    required = ("authorization_endpoint", "token_endpoint", "jwks_uri")
    for key in required:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise OidcError("OIDC 提供方元数据不完整")
    with _CACHE_LOCK:
        _discovery_cache[issuer] = (now + _DISCOVERY_TTL_SECONDS, dict(data))
    return dict(data)


def _get_jwks(jwks_uri: str) -> dict[str, Any]:
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _jwks_cache.get(jwks_uri)
        if cached is not None and cached[0] > now:
            return dict(cached[1])
    data = _http_get_json(jwks_uri)
    if not isinstance(data.get("keys"), list):
        raise OidcError("OIDC JWKS 格式无效")
    with _CACHE_LOCK:
        _jwks_cache[jwks_uri] = (now + _JWKS_TTL_SECONDS, dict(data))
    return dict(data)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    text = str(data or "")
    padding = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + padding)
    except (ValueError, binascii.Error) as exc:
        raise OidcError("OIDC 数据编码无效") from exc


def pkce_code_verifier() -> str:
    return secrets.token_urlsafe(64)


def pkce_code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(str(verifier).encode("ascii")).digest()
    return _b64url_encode(digest)


def build_authorization_url(
    settings, state: str, nonce: str, code_verifier: str
) -> str:
    metadata = discover(settings)
    endpoint = str(metadata["authorization_endpoint"])
    params = [
        ("client_id", str(settings.oidc_client_id)),
        ("redirect_uri", str(settings.oidc_redirect_uri)),
        ("response_type", "code"),
        ("scope", str(getattr(settings, "oidc_scopes", "") or "openid profile email")),
        ("state", str(state)),
        ("nonce", str(nonce)),
        ("code_challenge", pkce_code_challenge(code_verifier)),
        ("code_challenge_method", "S256"),
    ]
    parts = urlsplit(endpoint)
    existing = parse_qsl(parts.query, keep_blank_values=True)
    query = urlencode(existing + params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def exchange_code(settings, code: str, code_verifier: str) -> dict[str, Any]:
    metadata = discover(settings)
    token_endpoint = str(metadata["token_endpoint"])
    form = {
        "grant_type": "authorization_code",
        "code": str(code),
        "redirect_uri": str(settings.oidc_redirect_uri),
        "code_verifier": str(code_verifier),
        "client_id": str(settings.oidc_client_id),
        "client_secret": str(settings.oidc_client_secret),
    }
    return _http_post_form(token_endpoint, form)


def _jwk_to_public_key(jwk: dict[str, Any], alg: str):
    kind = jwk.get("kty")
    if kind == "RSA":
        try:
            n = int.from_bytes(_b64url_decode(str(jwk["n"])), "big")
            e = int.from_bytes(_b64url_decode(str(jwk["e"])), "big")
            if n <= 0 or e <= 0:
                raise ValueError("invalid RSA key")
            return rsa.RSAPublicNumbers(e, n).public_key()
        except (KeyError, ValueError, TypeError) as exc:
            raise OidcError("OIDC 公钥格式无效") from exc
    if kind == "EC":
        expected_crv = _ALGORITHMS.get(alg, (None, None, None))[2]
        crv = jwk.get("crv")
        if expected_crv and crv != expected_crv:
            raise OidcError("OIDC 公钥曲线与签名算法不匹配")
        if crv == "P-256":
            curve = ec.SECP256R1()
        elif crv == "P-384":
            curve = ec.SECP384R1()
        else:
            raise OidcError("不支持的 OIDC EC 公钥曲线")
        try:
            x = int.from_bytes(_b64url_decode(str(jwk["x"])), "big")
            y = int.from_bytes(_b64url_decode(str(jwk["y"])), "big")
            return ec.EllipticCurvePublicNumbers(x, y, curve).public_key()
        except (KeyError, ValueError, TypeError) as exc:
            raise OidcError("OIDC 公钥格式无效") from exc
    raise OidcError("不支持的 OIDC 签名密钥类型")


def _verify_signature(
    jwk: dict[str, Any], alg: str, signing_input: bytes, signature: bytes
) -> None:
    hash_cls, expected_kind, _expected_crv = _ALGORITHMS[alg]
    if jwk.get("kty") != expected_kind:
        raise OidcError("OIDC 公钥类型与签名算法不匹配")
    public_key = _jwk_to_public_key(jwk, alg)
    try:
        if expected_kind == "RSA":
            public_key.verify(signature, signing_input, padding.PKCS1v15(), hash_cls())
        else:
            key_size = (public_key.key_size + 7) // 8
            if len(signature) != key_size * 2:
                raise OidcError("ID Token 签名格式无效")
            r = int.from_bytes(signature[:key_size], "big")
            s = int.from_bytes(signature[key_size:], "big")
            der_signature = encode_dss_signature(r, s)
            public_key.verify(der_signature, signing_input, ec.ECDSA(hash_cls()))
    except InvalidSignature as exc:
        raise OidcError("ID Token 签名验证失败") from exc
    except OidcError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OidcError("ID Token 签名验证失败") from exc


def verify_id_token(settings, id_token: str, *, nonce: str) -> dict[str, Any]:
    token = str(id_token or "").strip()
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise OidcError("ID Token 格式无效")
    header_b64, payload_b64, signature_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise OidcError("ID Token 格式无效") from exc
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise OidcError("ID Token 格式无效")
    alg = str(header.get("alg") or "")
    if alg not in _ALGORITHMS:
        raise OidcError("不支持的 ID Token 签名算法")
    signature = _b64url_decode(signature_b64)
    metadata = discover(settings)
    jwks = _get_jwks(str(metadata["jwks_uri"]))
    keys = [item for item in jwks.get("keys", []) if isinstance(item, dict)]
    kid = header.get("kid")
    candidates = keys
    if kid is not None:
        candidates = [item for item in keys if item.get("kid") == kid]
    if not candidates and kid is None and len(keys) == 1:
        candidates = keys
    if not candidates:
        raise OidcError("未找到匹配的 OIDC 签名密钥")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    verified = False
    last_error: OidcError | None = None
    for jwk in candidates:
        try:
            _verify_signature(jwk, alg, signing_input, signature)
            verified = True
            break
        except OidcError as exc:
            last_error = exc
            continue
    if not verified:
        raise last_error or OidcError("ID Token 签名验证失败")

    expected_issuer = _normalize_issuer(str(getattr(settings, "oidc_issuer", "")))
    token_issuer = claims.get("iss")
    if (
        not expected_issuer
        or not isinstance(token_issuer, str)
        or _normalize_issuer(token_issuer) != expected_issuer
    ):
        raise OidcError("ID Token 签发者不匹配")

    client_id = str(getattr(settings, "oidc_client_id", "") or "")
    audience = claims.get("aud")
    if isinstance(audience, str):
        audiences = [audience]
    elif isinstance(audience, list):
        audiences = [item for item in audience if isinstance(item, str)]
    else:
        audiences = []
    if not client_id or client_id not in audiences:
        raise OidcError("ID Token 受众不匹配")

    now = time.time()
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise OidcError("ID Token 缺少过期时间")
    if now > float(exp) + _CLOCK_LEEWAY_SECONDS:
        raise OidcError("ID Token 已过期")

    iat = claims.get("iat")
    if iat is not None:
        if isinstance(iat, bool) or not isinstance(iat, (int, float)):
            raise OidcError("ID Token 签发时间无效")
        if float(iat) > now + _CLOCK_LEEWAY_SECONDS:
            raise OidcError("ID Token 签发时间无效")

    nbf = claims.get("nbf")
    if nbf is not None:
        if isinstance(nbf, bool) or not isinstance(nbf, (int, float)) or float(nbf) > now + _CLOCK_LEEWAY_SECONDS:
            raise OidcError("ID Token 尚未生效")

    nonce_claim = claims.get("nonce")
    if not isinstance(nonce_claim, str) or not nonce or not hmac.compare_digest(nonce_claim, str(nonce)):
        raise OidcError("ID Token nonce 校验失败")
    return claims


def _state_signing_key() -> bytes:
    """派生临时登录状态 cookie 的 HMAC 密钥，复用平台本地密钥管理。"""
    from .agent.llm_config import _load_or_create_key

    raw_key = _load_or_create_key()
    return hashlib.sha256(b"hsi-oidc-state:" + raw_key).digest()


def seal_state(payload: dict[str, Any], *, ttl: int = STATE_TTL_SECONDS) -> str:
    state_payload = dict(payload or {})
    now = time.time()
    default_exp = now + max(1, int(ttl))
    raw_exp = state_payload.get("exp")
    if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool):
        # 允许调用方早先设定的 exp，但绝不超过允许的最大有效期。
        state_payload["exp"] = min(float(raw_exp), default_exp)
    else:
        state_payload["exp"] = default_exp
    body = json.dumps(state_payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    body_part = _b64url_encode(body)
    signature = hmac.new(
        _state_signing_key(), body_part.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{body_part}.{_b64url_encode(signature)}"


def unseal_state(token: str) -> dict[str, Any]:
    raw = str(token or "").strip()
    parts = raw.split(".")
    if len(parts) != 2 or not all(parts):
        raise OidcError("登录状态无效")
    body_part, signature_part = parts
    expected = hmac.new(
        _state_signing_key(), body_part.encode("ascii"), hashlib.sha256
    ).digest()
    actual = _b64url_decode(signature_part)
    if not hmac.compare_digest(expected, actual):
        raise OidcError("登录状态无效")
    try:
        payload = json.loads(_b64url_decode(body_part).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise OidcError("登录状态无效") from exc
    if not isinstance(payload, dict):
        raise OidcError("登录状态无效")
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise OidcError("登录状态无效")
    if time.time() > float(exp):
        raise OidcError("登录状态已过期，请重试")
    return payload


def _clean_username_part(raw: Any) -> str:
    text = str(raw or "").strip()
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", text)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip(".-_")
    return cleaned[:64]


def _username_candidates(claims: dict[str, Any]) -> list[str]:
    email = str(claims.get("email") or "").strip()
    local_part = email.split("@", 1)[0] if "@" in email else email
    # 第一个候选保留 preferred_username 原貌，便于冲突时做既有账号匹配。
    raw_candidates = [
        claims.get("preferred_username"),
        local_part,
        claims.get("name"),
        claims.get("sub"),
    ]
    result: list[str] = []
    for raw in raw_candidates:
        cleaned = _clean_username_part(raw)
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


def _username_taken(session: Session, username: str) -> bool:
    return (
        session.scalar(select(User.id).where(func.lower(User.username) == username.lower()))
        is not None
    )


def _unique_username(session: Session, base: str, subject: str) -> str:
    base = base or "user"
    if not _username_taken(session, base):
        return base
    suffix_raw = re.sub(r"[^A-Za-z0-9_.-]", "", subject) or secrets.token_hex(3)
    suffix = suffix_raw[:6]
    candidate = f"{base[: max(1, 64 - len(suffix) - 1)]}-{suffix}"
    if not _username_taken(session, candidate):
        return candidate
    counter = 2
    while True:
        tail = f"-{suffix}{counter}"
        candidate = f"{base[: max(1, 64 - len(tail))]}{tail}"
        if not _username_taken(session, candidate):
            return candidate
        counter += 1


def resolve_role(settings, claims: dict[str, Any]) -> str:
    admin_groups_raw = str(getattr(settings, "oidc_admin_group", "") or "")
    admin_groups = [item.strip() for item in admin_groups_raw.split(",") if item.strip()]
    if admin_groups:
        raw_groups = claims.get("groups")
        if isinstance(raw_groups, str):
            groups = [item for item in re.split(r"[\s,]+", raw_groups) if item]
        elif isinstance(raw_groups, (list, tuple, set)):
            groups = [str(item).strip() for item in raw_groups if str(item).strip()]
        else:
            groups = []
        if any(group in admin_groups for group in groups):
            return "admin"
    default_role = str(getattr(settings, "oidc_default_role", "") or "").strip().lower()
    return default_role if default_role in ROLES else "researcher"


def resolve_oidc_user(
    session: Session, settings, claims: dict[str, Any]
) -> tuple[User, bool]:
    """按 oidc_subject / email / username 解析或创建本地用户。"""
    subject = str(claims.get("sub") or "").strip()[:255]
    if not subject:
        raise OidcError("ID Token 缺少用户标识 sub")
    email = str(claims.get("email") or "").strip()[:255]

    user = session.scalar(select(User).where(User.oidc_subject == subject))
    if user is not None:
        if not user.is_active:
            raise OidcError("账号已停用，请联系管理员")
        if email and user.email != email:
            user.email = email
        return user, False

    candidates = _username_candidates(claims)
    matched: User | None = None
    if email:
        matched = session.scalar(
            select(User).where(func.lower(User.email) == email.lower())
        )
        if matched is not None:
            if not matched.is_active:
                raise OidcError("账号已停用，请联系管理员")
            if matched.oidc_subject and matched.oidc_subject != subject:
                raise OidcError("该账号已绑定其他单点登录身份，请联系管理员")
    if matched is None:
        for candidate in candidates:
            existing = session.scalar(
                select(User).where(func.lower(User.username) == candidate.lower())
            )
            if existing is None:
                continue
            if not existing.is_active:
                raise OidcError("账号已停用，请联系管理员")
            if existing.oidc_subject and existing.oidc_subject != subject:
                # 用户名已被其他 SSO 身份占用：按冲突规则创建带后缀的新账号。
                continue
            matched = existing
            break
    if matched is not None:
        matched.oidc_subject = subject
        if email:
            matched.email = email
        session.flush()
        return matched, False

    if not bool(getattr(settings, "oidc_auto_create_users", True)):
        raise OidcError("未找到匹配账号，请联系管理员")

    base = candidates[0] if candidates else _clean_username_part(f"user-{subject[:8]}")
    username = _unique_username(session, base, subject)
    display_name = str(claims.get("name") or "").strip()[:128] or username
    role = resolve_role(settings, claims)
    user = User(
        username=username,
        display_name=display_name,
        # 随机不可预测密码，确保 OIDC 账号无法通过本地密码登录。
        password_hash=hash_password(secrets.token_urlsafe(32)),
        role=role,
        is_active=True,
        email=email,
        oidc_subject=subject,
    )
    session.add(user)
    session.flush()
    return user, True


def build_oidc_error_url(message: str) -> str:
    return f"/?oidc_error={quote(str(message or '单点登录失败'))}"
