from __future__ import annotations

import base64
import hashlib
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from sqlalchemy import func, select

ISSUER = "https://idp.example.com"
CLIENT_ID = "hsi-client"
CLIENT_SECRET = "hsi-secret"
REDIRECT_URI = "http://testserver/api/auth/oidc/callback"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_b64(value: int) -> str:
    return _b64url(value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big"))


class FakeOidcProvider:
    def __init__(self) -> None:
        self.rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other_rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.ec_key = ec.generate_private_key(ec.SECP256R1())
        rsa_pub = self.rsa_key.public_key().public_numbers()
        ec_pub = self.ec_key.public_key().public_numbers()
        self.jwks = [
            {
                "kty": "RSA",
                "kid": "rsa-1",
                "use": "sig",
                "alg": "RS256",
                "n": _int_b64(rsa_pub.n),
                "e": _int_b64(rsa_pub.e),
            },
            {
                "kty": "EC",
                "kid": "ec-1",
                "use": "sig",
                "alg": "ES256",
                "crv": "P-256",
                "x": _b64url(ec_pub.x.to_bytes(32, "big")),
                "y": _b64url(ec_pub.y.to_bytes(32, "big")),
            },
        ]
        self.discovery = {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/authorize",
            "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks",
        }
        self.code = "auth-code-123"
        self.id_token = ""
        self.error: Exception | None = None
        self.get_calls: list[str] = []
        self.post_calls: list[dict] = []

    def sign_token(
        self,
        claims: dict,
        *,
        key: str = "rsa",
        kid: str | None = None,
        alg: str | None = None,
    ) -> str:
        if key == "ec":
            private_key = self.ec_key
            kid = kid or "ec-1"
            alg = alg or "ES256"
        else:
            private_key = self.rsa_key if key == "rsa" else self.other_rsa_key
            kid = kid or "rsa-1"
            alg = alg or "RS256"
        header = {"alg": alg, "typ": "JWT", "kid": kid}
        header_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode())
        payload_b64 = _b64url(json.dumps(claims, separators=(",", ":")).encode())
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        if alg.startswith("RS"):
            hash_alg = {"RS256": hashes.SHA256(), "RS384": hashes.SHA384(), "RS512": hashes.SHA512()}[alg]
            signature = private_key.sign(signing_input, padding.PKCS1v15(), hash_alg)
        elif alg.startswith("ES"):
            hash_alg = {"ES256": hashes.SHA256(), "ES384": hashes.SHA384()}[alg]
            der = private_key.sign(signing_input, ec.ECDSA(hash_alg))
            r, s = decode_dss_signature(der)
            size = (private_key.key_size + 7) // 8
            signature = r.to_bytes(size, "big") + s.to_bytes(size, "big")
        else:
            raise ValueError(alg)
        return f"{header_b64}.{payload_b64}.{_b64url(signature)}"

    def get_json(self, url: str, timeout: float = 10.0):
        self.get_calls.append(url)
        if url == f"{ISSUER.rstrip('/')}/.well-known/openid-configuration":
            return dict(self.discovery)
        if url == self.discovery["jwks_uri"]:
            return {"keys": self.jwks}
        raise __import__("hsi_platform.services.oidc", fromlist=["OidcError"]).OidcError(
            "未知 OIDC 端点"
        )

    def post_form(self, url: str, data: dict, timeout: float = 10.0):
        self.post_calls.append({"url": url, "data": dict(data)})
        if self.error is not None:
            raise self.error
        if url != self.discovery["token_endpoint"]:
            from hsi_platform.services.oidc import OidcError

            raise OidcError("令牌端点错误")
        if data.get("code") != self.code:
            from hsi_platform.services.oidc import OidcError

            raise OidcError("OIDC 令牌交换失败：invalid_grant")
        return {
            "id_token": self.id_token,
            "access_token": "access-token",
            "token_type": "Bearer",
            "expires_in": 300,
        }


@pytest.fixture()
def oidc_env(isolated_platform, monkeypatch):
    from fastapi.testclient import TestClient

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services import oidc as oidc_service
    from hsi_platform.services.auth import reset_login_limiter

    provider = FakeOidcProvider()
    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    monkeypatch.setenv("HISPLATFORM_OIDC_ENABLED", "1")
    monkeypatch.setenv("HISPLATFORM_OIDC_PROVIDER_NAME", "Test SSO")
    monkeypatch.setenv("HISPLATFORM_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("HISPLATFORM_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("HISPLATFORM_OIDC_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("HISPLATFORM_OIDC_REDIRECT_URI", REDIRECT_URI)
    monkeypatch.setenv("HISPLATFORM_OIDC_SCOPES", "openid profile email")
    monkeypatch.setenv("HISPLATFORM_OIDC_AUTO_CREATE_USERS", "1")
    monkeypatch.setenv("HISPLATFORM_OIDC_DEFAULT_ROLE", "researcher")
    monkeypatch.setenv("HISPLATFORM_OIDC_ADMIN_GROUP", "")
    monkeypatch.setattr(oidc_service, "_http_get_json", provider.get_json)
    monkeypatch.setattr(oidc_service, "_http_post_form", provider.post_form)
    oidc_service.reset_oidc_cache()
    reset_login_limiter()
    reset_settings_cache()
    app = create_app(start_scheduler=False)
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, provider=provider)
    finally:
        oidc_service.reset_oidc_cache()
        reset_login_limiter()
        reset_settings_cache()


def _begin_login(client):
    from hsi_platform.services.oidc import OIDC_STATE_COOKIE, unseal_state

    response = client.get("/api/auth/oidc/login", follow_redirects=False)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    parsed = urlparse(location)
    query = parse_qs(parsed.query)
    raw_cookie = response.cookies.get(OIDC_STATE_COOKIE)
    assert raw_cookie
    stored = unseal_state(raw_cookie)
    return SimpleNamespace(
        response=response,
        location=location,
        parsed=parsed,
        query=query,
        stored=stored,
        raw_cookie=raw_cookie,
    )


def _claims(login, **overrides):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "sub-123",
        "email": "alice@example.com",
        "email_verified": True,
        "name": "Alice",
        "preferred_username": "alice",
        "nonce": login.stored["nonce"],
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    return claims


def _finish_callback(
    client,
    provider,
    login,
    claims,
    *,
    sign_key="rsa",
    kid=None,
    alg=None,
    state=None,
    code=None,
):
    provider.id_token = provider.sign_token(
        claims, key=sign_key, kid=kid, alg=alg
    )
    params = {
        "code": provider.code if code is None else code,
        "state": login.stored["state"] if state is None else state,
    }
    return client.get(
        "/api/auth/oidc/callback", params=params, follow_redirects=False
    )


def _assert_error_redirect(response, fragment: str) -> None:
    assert response.status_code == 302, response.text
    parsed = urlparse(response.headers["location"])
    assert parsed.path == "/"
    query = parse_qs(parsed.query)
    assert "oidc_error" in query, response.headers["location"]
    message = query["oidc_error"][0]
    assert fragment in message, message


def _user_count() -> int:
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User

    session = get_session_factory()()
    try:
        return int(session.scalar(select(func.count(User.id))) or 0)
    finally:
        session.close()


def _find_user(username: str):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User

    session = get_session_factory()()
    try:
        return session.scalar(select(User).where(User.username == username))
    finally:
        session.close()


def test_oidc_disabled_status_and_login(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services.oidc import reset_oidc_cache

    reset_oidc_cache()
    reset_settings_cache()
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        status = client.get("/api/auth/oidc/status")
        assert status.status_code == 200
        assert status.json() == {
            "enabled": False,
            "provider_name": "SSO",
            "login_url": "/api/auth/oidc/login",
        }
        auth_status = client.get("/api/auth/status").json()
        assert auth_status["oidc"] == status.json()
        login = client.get("/api/auth/oidc/login", follow_redirects=False)
        assert login.status_code in (400, 404)
        assert "detail" in login.json()
    reset_oidc_cache()
    reset_settings_cache()


def test_seal_state_roundtrip_and_tamper(isolated_platform):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services.oidc import OidcError, seal_state, unseal_state

    reset_settings_cache()
    sealed = seal_state({"state": "s", "nonce": "n", "code_verifier": "v"})
    payload = unseal_state(sealed)
    assert payload["state"] == "s"
    assert payload["nonce"] == "n"
    assert payload["code_verifier"] == "v"
    assert payload["exp"] > time.time()

    body, signature = sealed.split(".")
    changed = ("B" if body[0] != "B" else "C") + body[1:]
    with pytest.raises(OidcError):
        unseal_state(f"{changed}.{signature}")
    with pytest.raises(OidcError):
        unseal_state("not-a-valid-token")
    with pytest.raises(OidcError):
        unseal_state(f"{body}.{signature[:-1]}")


def test_oidc_login_redirect_and_pkce(oidc_env):
    from hsi_platform.services.oidc import OIDC_STATE_COOKIE, pkce_code_challenge

    client = oidc_env.client
    status = client.get("/api/auth/oidc/status").json()
    assert status == {
        "enabled": True,
        "provider_name": "Test SSO",
        "login_url": "/api/auth/oidc/login",
    }
    assert client.get("/api/auth/status").json()["oidc"]["enabled"] is True

    login = _begin_login(client)
    assert login.parsed.scheme == "https"
    assert login.parsed.netloc == "idp.example.com"
    assert login.parsed.path == "/authorize"
    query = login.query
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["response_type"] == ["code"]
    assert query["scope"] == ["openid profile email"]
    assert query["state"] == [login.stored["state"]]
    assert query["nonce"] == [login.stored["nonce"]]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [
        pkce_code_challenge(login.stored["code_verifier"])
    ]
    assert len(login.stored["state"]) >= 20
    assert len(login.stored["nonce"]) >= 20

    set_cookies = login.response.headers.get_list("set-cookie")
    state_cookie = next(
        item for item in set_cookies if item.lower().startswith(OIDC_STATE_COOKIE)
    )
    assert "HttpOnly" in state_cookie
    assert "SameSite=lax" in state_cookie or "samesite=lax" in state_cookie.lower()
    assert "Path=/api/auth/oidc" in state_cookie
    assert "Max-Age=600" in state_cookie


def test_oidc_callback_creates_and_reuses_user(oidc_env):
    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(client, provider, login, _claims(login))
    assert callback.status_code == 302, callback.text
    assert callback.headers["location"] == "/"
    assert callback.cookies.get("hsi_session")
    assert provider.post_calls
    posted = provider.post_calls[0]["data"]
    assert posted["grant_type"] == "authorization_code"
    assert posted["client_id"] == CLIENT_ID
    assert posted["client_secret"] == CLIENT_SECRET
    assert posted["redirect_uri"] == REDIRECT_URI
    assert posted["code_verifier"] == login.stored["code_verifier"]

    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    user = me.json()["user"]
    assert user["username"] == "alice"
    assert user["email"] == "alice@example.com"
    assert user["role"] == "researcher"
    assert user["mfa_enabled"] is False
    first_id = user["id"]
    assert _user_count() == 1
    record = _find_user("alice")
    assert record.oidc_subject == "sub-123"

    # 二次登录同一 sub（issuer 末尾斜杠兼容）不应重复建号
    second_login = _begin_login(client)
    second_claims = _claims(
        second_login, iss=f"{ISSUER}/", email="alice@example.com", name="Alice 2"
    )
    second = _finish_callback(client, provider, second_login, second_claims)
    assert second.status_code == 302
    assert second.headers["location"] == "/"
    me_second = client.get("/api/auth/me")
    assert me_second.status_code == 200
    assert me_second.json()["user"]["id"] == first_id
    assert _user_count() == 1


def test_oidc_callback_accepts_es256(oidc_env):
    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    claims = _claims(
        login,
        sub="sub-ec",
        email="ec@example.com",
        name="Elliptic User",
        preferred_username="ecuser",
    )
    callback = _finish_callback(
        client, provider, login, claims, sign_key="ec", kid="ec-1", alg="ES256"
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/"
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["user"]["username"] == "ecuser"
    assert _find_user("ecuser").oidc_subject == "sub-ec"


def test_oidc_role_mapping_and_default_fallback(oidc_env, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services.oidc import resolve_role

    client = oidc_env.client
    provider = oidc_env.provider
    monkeypatch.setenv("HISPLATFORM_OIDC_ADMIN_GROUP", "platform-admins, ops")
    reset_settings_cache()
    login = _begin_login(client)
    claims = _claims(
        login,
        sub="sub-admin",
        email="admin@example.com",
        preferred_username="oidc-admin",
        groups=["platform-admins"],
    )
    callback = _finish_callback(client, provider, login, claims)
    assert callback.status_code == 302
    assert callback.headers["location"] == "/"
    assert client.get("/api/auth/me").json()["user"]["role"] == "admin"

    # 空格分隔的 groups 串也能命中；非法默认角色回退 researcher
    settings = SimpleNamespace(oidc_admin_group="platform-admins", oidc_default_role="owner")
    assert (
        resolve_role(settings, {"groups": "other platform-admins"}) == "admin"
    )
    assert resolve_role(settings, {"groups": ["other"]}) == "researcher"
    assert (
        resolve_role(
            SimpleNamespace(oidc_admin_group="", oidc_default_role="viewer"), {}
        )
        == "viewer"
    )


def test_oidc_existing_local_user_bound_by_email(oidc_env):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User
    from hsi_platform.services.auth import hash_password

    session = get_session_factory()()
    try:
        local = User(
            username="bob_local",
            display_name="Bob Local",
            password_hash=hash_password("AnotherPass123!"),
            role="viewer",
            is_active=True,
            email="bob@example.com",
            oidc_subject="",
        )
        session.add(local)
        session.commit()
        local_id = local.id
    finally:
        session.close()

    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(
        client,
        provider,
        login,
        _claims(
            login,
            sub="sub-bob",
            email="BOB@example.com",
            preferred_username="different-name",
            name="Bob",
        ),
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/"
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    payload = me.json()["user"]
    assert payload["id"] == local_id
    assert payload["username"] == "bob_local"
    assert payload["role"] == "viewer"
    assert payload["email"] == "BOB@example.com"
    assert _user_count() == 1
    stored = _find_user("bob_local")
    assert stored.oidc_subject == "sub-bob"


def test_oidc_unverified_email_does_not_bind_existing_local_user(oidc_env):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User
    from hsi_platform.services.auth import hash_password

    session = get_session_factory()()
    try:
        local = User(
            username="bob_local",
            display_name="Bob Local",
            password_hash=hash_password("AnotherPass123!"),
            role="viewer",
            is_active=True,
            email="bob@example.com",
            oidc_subject="",
        )
        session.add(local)
        session.commit()
        local_id = local.id
    finally:
        session.close()

    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(
        client,
        provider,
        login,
        _claims(
            login,
            sub="sub-evil",
            email="bob@example.com",
            email_verified=False,
            preferred_username="bob_sso",
            name="Bob SSO",
        ),
    )
    assert callback.status_code == 302, callback.text
    assert callback.headers["location"] == "/"
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    payload = me.json()["user"]
    assert payload["id"] != local_id
    assert payload["username"] != "bob_local"
    assert payload["role"] == "researcher"
    assert payload["email"] == ""
    assert _user_count() == 2
    stored = _find_user("bob_local")
    assert stored.oidc_subject == ""
    assert stored.email == "bob@example.com"


def test_oidc_does_not_bind_existing_username_without_subject(oidc_env):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User
    from hsi_platform.services.auth import hash_password

    session = get_session_factory()()
    try:
        local = User(
            username="carol",
            display_name="Carol Local",
            password_hash=hash_password("AnotherPass123!"),
            role="admin",
            is_active=True,
            email="carol@example.com",
            oidc_subject="",
        )
        session.add(local)
        session.commit()
        local_id = local.id
    finally:
        session.close()

    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(
        client,
        provider,
        login,
        _claims(
            login,
            sub="sub-carol",
            email="other@example.com",
            email_verified=True,
            preferred_username="carol",
            name="Carol SSO",
        ),
    )
    assert callback.status_code == 302, callback.text
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    payload = me.json()["user"]
    assert payload["id"] != local_id
    assert payload["username"].startswith("carol-")
    assert payload["role"] == "researcher"
    assert _user_count() == 2
    stored = _find_user("carol")
    assert stored.oidc_subject == ""
    assert stored.role == "admin"


def test_oidc_username_conflict_appends_sub_prefix(oidc_env):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User
    from hsi_platform.services.auth import hash_password

    session = get_session_factory()()
    try:
        session.add(
            User(
                username="alice",
                display_name="Old Alice",
                password_hash=hash_password("AnotherPass123!"),
                role="researcher",
                is_active=True,
                email="old@example.com",
                oidc_subject="sub-old",
            )
        )
        session.commit()
    finally:
        session.close()

    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(
        client,
        provider,
        login,
        _claims(
            login,
            sub="abcdef-uuid",
            email="new@example.com",
            preferred_username="alice",
        ),
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/"
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["user"]["username"] == "alice-abcdef"
    assert _user_count() == 2
    assert _find_user("alice").oidc_subject == "sub-old"


def test_oidc_rejects_inactive_user_and_unknown_email(oidc_env):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User
    from hsi_platform.services.auth import hash_password

    session = get_session_factory()()
    try:
        session.add(
            User(
                username="disabled",
                display_name="Disabled",
                password_hash=hash_password("AnotherPass123!"),
                role="researcher",
                is_active=False,
                email="disabled@example.com",
            )
        )
        session.commit()
    finally:
        session.close()

    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(
        client,
        provider,
        login,
        _claims(
            login,
            sub="sub-disabled",
            email="disabled@example.com",
            preferred_username="disabled",
        ),
    )
    _assert_error_redirect(callback, "停用")
    assert client.get("/api/auth/me").status_code == 401
    assert _user_count() == 1


def test_oidc_auto_create_users_false_rejects_unknown(oidc_env, monkeypatch):
    from hsi_platform.config import reset_settings_cache

    monkeypatch.setenv("HISPLATFORM_OIDC_AUTO_CREATE_USERS", "0")
    reset_settings_cache()
    client = oidc_env.client
    provider = oidc_env.provider
    login = _begin_login(client)
    callback = _finish_callback(
        client,
        provider,
        login,
        _claims(
            login,
            sub="sub-new",
            email="new@example.com",
            preferred_username="newbie",
        ),
    )
    _assert_error_redirect(callback, "未找到匹配账号")
    assert client.get("/api/auth/me").status_code == 401
    assert _user_count() == 0


def test_oidc_rejects_invalid_tokens_and_state(oidc_env):
    from hsi_platform.services.oidc import OidcError

    client = oidc_env.client
    provider = oidc_env.provider

    scenarios = [
        (
            "bad-signature",
            {"sign_key": "rsa_other", "kid": "rsa-1"},
            {},
            "签名",
        ),
        ("bad-aud", {}, {"aud": "other-client"}, "受众"),
        ("bad-nonce", {}, {"nonce": "wrong-nonce"}, "nonce"),
        ("expired", {}, {"exp": int(time.time()) - 3600}, "过期"),
        ("bad-issuer", {}, {"iss": "https://evil.example.com"}, "签发者"),
    ]
    for name, sign_kwargs, claim_overrides, fragment in scenarios:
        login = _begin_login(client)
        callback = _finish_callback(
            client,
            provider,
            login,
            _claims(login, **claim_overrides),
            **sign_kwargs,
        )
        _assert_error_redirect(callback, fragment)
        assert client.get("/api/auth/me").status_code == 401, name

    # state 参数不匹配
    login = _begin_login(client)
    callback = _finish_callback(
        client, provider, login, _claims(login), state="wrong-state"
    )
    _assert_error_redirect(callback, "登录状态")
    assert client.get("/api/auth/me").status_code == 401

    # 缺少 state cookie
    missing = client.get(
        "/api/auth/oidc/callback",
        params={"code": "abc", "state": "xyz"},
        follow_redirects=False,
    )
    _assert_error_redirect(missing, "登录状态")

    # IdP 返回 error 参数
    idp_error = client.get(
        "/api/auth/oidc/callback",
        params={"error": "access_denied", "error_description": "用户拒绝授权"},
        follow_redirects=False,
    )
    _assert_error_redirect(idp_error, "用户拒绝授权")

    # 令牌交换失败
    provider.error = OidcError("OIDC 令牌交换失败：invalid_grant")
    login = _begin_login(client)
    callback = _finish_callback(client, provider, login, _claims(login))
    _assert_error_redirect(callback, "令牌交换失败")
    assert client.get("/api/auth/me").status_code == 401


def test_oidc_login_discovery_failure_returns_502(oidc_env, monkeypatch):
    from hsi_platform.services import oidc as oidc_service

    def fail_get(url, timeout=10.0):
        raise oidc_service.OidcError("无法连接 OIDC 提供方")

    monkeypatch.setattr(oidc_service, "_http_get_json", fail_get)
    oidc_service.reset_oidc_cache()
    response = oidc_env.client.get("/api/auth/oidc/login", follow_redirects=False)
    assert response.status_code == 502
    assert "无法连接" in response.json()["detail"]


def test_oidc_authorization_endpoint_preserves_existing_query(oidc_env):
    from hsi_platform.services.oidc import reset_oidc_cache

    provider = oidc_env.provider
    provider.discovery["authorization_endpoint"] = f"{ISSUER}/authorize?prompt=login"
    reset_oidc_cache()
    login = _begin_login(oidc_env.client)
    assert login.parsed.path == "/authorize"
    assert login.query["prompt"] == ["login"]
    assert login.query["response_type"] == ["code"]
    assert login.query["state"] == [login.stored["state"]]
