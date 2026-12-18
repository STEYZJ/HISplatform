from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from urllib.parse import parse_qs, urlparse

import pytest

PASSWORD = "StrongPass123!"
LUCKY_TOTP_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # ASCII "12345678901234567890"


@pytest.fixture()
def api_auth(isolated_platform, monkeypatch):
    from fastapi.testclient import TestClient

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services.auth import reset_login_limiter

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    reset_login_limiter()
    reset_settings_cache()
    app = create_app(start_scheduler=False)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        reset_login_limiter()
        reset_settings_cache()


def _setup_admin(client):
    response = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


def _login(client, username="admin", password=PASSWORD, **extra):
    return client.post(
        "/api/auth/login",
        json={"username": username, "password": password, **extra},
    )


def _db_user(username="admin"):
    from sqlalchemy import select

    from hsi_platform.db import get_session_factory
    from hsi_platform.models import User

    session = get_session_factory()()
    try:
        return session.scalar(select(User).where(User.username == username))
    finally:
        session.close()


def _enable_mfa(client):
    from hsi_platform.services.mfa import totp_code

    setup = client.post("/api/auth/mfa/setup")
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    code = totp_code(secret, time.time())
    enabled = client.post("/api/auth/mfa/enable", json={"code": code})
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["recovery_codes"]


def test_totp_rfc6238_vectors_and_window():
    from hsi_platform.services.mfa import (
        generate_totp_secret,
        totp_code,
        verify_totp,
    )

    assert totp_code(LUCKY_TOTP_SECRET, 59) == "287082"
    assert totp_code(LUCKY_TOTP_SECRET, 1111111109) == "081804"
    assert totp_code(LUCKY_TOTP_SECRET, 1234567890) == "005924"
    assert totp_code(LUCKY_TOTP_SECRET, 2000000000) == "279037"
    # 小写/带空格密钥也可正常解码
    assert totp_code(LUCKY_TOTP_SECRET.lower(), 59) == "287082"

    secret = generate_totp_secret()
    assert 24 <= len(secret) <= 40
    base64.b32decode(secret + "=" * (-len(secret) % 8))

    timestamp = 1_700_000_000
    code = totp_code(secret, timestamp)
    assert verify_totp(secret, code, timestamp=timestamp)
    assert verify_totp(secret, f" {code[:3]} {code[3:]} ", timestamp=timestamp)
    # 允许前后一个时间步
    assert verify_totp(secret, code, timestamp=timestamp + 30, window=1)
    assert verify_totp(secret, code, timestamp=timestamp - 30, window=1)
    assert not verify_totp(secret, code, timestamp=timestamp + 60, window=1)
    assert verify_totp(secret, code, timestamp=timestamp, window=0)
    assert not verify_totp(secret, "000000", timestamp=timestamp + 120, window=1)
    assert not verify_totp(secret, "abcdef", timestamp=timestamp)
    assert not verify_totp("not-base32!!", code, timestamp=timestamp)


def test_otpauth_url_and_recovery_codes():
    from hsi_platform.services.mfa import (
        build_otpauth_url,
        generate_recovery_codes,
        hash_recovery_code,
        verify_and_consume_recovery_code,
    )

    url = build_otpauth_url("ABC DEF", "alice@example.com", "HIS platform")
    assert url.startswith("otpauth://totp/")
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    assert parsed.netloc == "totp"
    assert query["secret"] == ["ABC DEF"]
    assert query["issuer"] == ["HIS platform"]
    assert query["algorithm"] == ["SHA1"]
    assert query["digits"] == ["6"]
    assert query["period"] == ["30"]

    codes = generate_recovery_codes(8)
    assert len(codes) == 8
    assert len(set(codes)) == 8
    for code in codes:
        assert re.fullmatch(r"[A-Z0-9]{4}-[A-Z0-9]{4}", code)
        assert hash_recovery_code(code) == hash_recovery_code(code.lower().replace("-", " "))
        assert len(hash_recovery_code(code)) == 64

    stored = json.dumps([hash_recovery_code(code) for code in codes])
    ok, updated = verify_and_consume_recovery_code(stored, codes[0].lower())
    assert ok
    remaining = json.loads(updated)
    assert len(remaining) == 7
    assert hash_recovery_code(codes[0]) not in remaining
    reused_ok, _ = verify_and_consume_recovery_code(updated, codes[0])
    assert not reused_ok
    bad_ok, same = verify_and_consume_recovery_code(updated, "WRONG-CODE")
    assert not bad_ok and same == updated


def test_mfa_full_lifecycle_and_login(api_auth):
    from hsi_platform.services import auth as auth_service
    from hsi_platform.services.mfa import totp_code

    _setup_admin(api_auth)
    status = api_auth.get("/api/auth/status")
    assert status.status_code == 200
    assert status.json()["oidc"]["enabled"] is False
    assert status.json()["user"]["mfa_enabled"] is False

    setup = api_auth.post("/api/auth/mfa/setup")
    assert setup.status_code == 200, setup.text
    setup_payload = setup.json()
    secret = setup_payload["secret"]
    assert setup_payload["account"] == "admin"
    assert setup_payload["issuer"] == "HISplatform"
    assert setup_payload["otpauth_url"].startswith("otpauth://totp/")
    assert setup.json()["secret"] not in json.dumps(_db_user().mfa_secret_encrypted)

    bad = api_auth.post("/api/auth/mfa/enable", json={"code": "000000"})
    assert bad.status_code == 400 and bad.json()["detail"] == "验证码错误"

    code = totp_code(secret, time.time())
    enabled = api_auth.post("/api/auth/mfa/enable", json={"code": code})
    assert enabled.status_code == 200, enabled.text
    enabled_payload = enabled.json()
    assert enabled_payload["ok"] is True
    assert enabled_payload["mfa_enabled"] is True
    recovery_codes = enabled_payload["recovery_codes"]
    assert len(recovery_codes) == 8
    assert len(set(recovery_codes)) == 8

    me = api_auth.get("/api/auth/me")
    assert me.status_code == 200
    user_payload = me.json()["user"]
    assert user_payload["mfa_enabled"] is True
    assert user_payload["email"] == ""
    serialized = json.dumps(me.json(), ensure_ascii=False)
    assert secret not in serialized
    assert "mfa_secret" not in serialized
    assert "recovery_codes" not in serialized
    assert "mfa_recovery_codes" not in serialized

    stored = _db_user()
    assert stored.mfa_enabled is True
    assert stored.mfa_secret_encrypted and stored.mfa_secret_encrypted != secret
    hashed_codes = json.loads(stored.mfa_recovery_codes)
    assert len(hashed_codes) == 8
    assert all(code not in stored.mfa_recovery_codes for code in recovery_codes)

    assert api_auth.post("/api/auth/logout").status_code == 200

    no_code = _login(api_auth)
    assert no_code.status_code == 401
    assert no_code.json()["detail"] == "需要双因素验证码"
    assert no_code.headers.get("x-mfa-required") == "1"

    wrong = _login(api_auth, mfa_code="000000")
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "双因素验证码错误"
    with auth_service._login_limiter._lock:
        entries = [
            entry
            for key, entry in auth_service._login_limiter._entries.items()
            if key[1] == "admin"
        ]
    assert entries and len(entries[0].failures) >= 1

    right = _login(api_auth, mfa_code=totp_code(secret, time.time()))
    assert right.status_code == 200, right.text
    assert right.json()["user"]["mfa_enabled"] is True
    assert api_auth.get("/api/auth/me").status_code == 200
    with auth_service._login_limiter._lock:
        assert not any(
            key[1] == "admin"
            for key in auth_service._login_limiter._entries
        )

    # 恢复码只能使用一次
    assert api_auth.post("/api/auth/logout").status_code == 200
    recovery_login = _login(api_auth, recovery_code=recovery_codes[0])
    assert recovery_login.status_code == 200, recovery_login.text
    assert len(json.loads(_db_user().mfa_recovery_codes)) == 7

    assert api_auth.post("/api/auth/logout").status_code == 200
    reused = _login(api_auth, recovery_code=recovery_codes[0])
    assert reused.status_code == 401
    assert reused.json()["detail"] == "双因素验证码错误"

    # 重新登录后测试关闭 MFA
    login_ok = _login(api_auth, recovery_code=recovery_codes[1])
    assert login_ok.status_code == 200, login_ok.text

    wrong_password = api_auth.post(
        "/api/auth/mfa/disable",
        json={"password": "wrong-password", "code": totp_code(secret, time.time())},
    )
    assert wrong_password.status_code == 400

    missing_code = api_auth.post(
        "/api/auth/mfa/disable", json={"password": PASSWORD}
    )
    assert missing_code.status_code == 400

    wrong_code = api_auth.post(
        "/api/auth/mfa/disable",
        json={"password": PASSWORD, "code": "000000"},
    )
    assert wrong_code.status_code == 400

    disabled = api_auth.post(
        "/api/auth/mfa/disable",
        json={"password": PASSWORD, "code": totp_code(secret, time.time())},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json() == {"ok": True, "mfa_enabled": False}
    stored = _db_user()
    assert stored.mfa_enabled is False
    assert stored.mfa_secret_encrypted == ""
    assert stored.mfa_recovery_codes == "[]"

    assert api_auth.post("/api/auth/logout").status_code == 200
    assert _login(api_auth).status_code == 200


def test_mfa_disable_accepts_recovery_code(api_auth):
    _setup_admin(api_auth)
    _secret, recovery_codes = _enable_mfa(api_auth)
    disabled = api_auth.post(
        "/api/auth/mfa/disable",
        json={"password": PASSWORD, "recovery_code": recovery_codes[0]},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["mfa_enabled"] is False
    stored = _db_user()
    assert stored.mfa_enabled is False
    assert stored.mfa_recovery_codes == "[]"


def test_mfa_endpoints_reject_when_auth_disabled(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app

    reset_settings_cache()
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        for path, body in (
            ("/api/auth/mfa/setup", None),
            ("/api/auth/mfa/enable", {"code": "123456"}),
            ("/api/auth/mfa/disable", {"password": PASSWORD, "code": "123456"}),
        ):
            if body is None:
                response = client.post(path)
            else:
                response = client.post(path, json=body)
            assert response.status_code == 400, response.text
            assert response.json()["detail"] == "认证已禁用"
    reset_settings_cache()


def test_mfa_hash_and_user_payload_do_not_expose_secret():
    from types import SimpleNamespace

    from hsi_platform.services.auth import user_payload

    user = SimpleNamespace(
        id=1,
        username="alice",
        display_name="Alice",
        role="researcher",
        is_active=True,
        email="alice@example.com",
        mfa_enabled=True,
        mfa_secret_encrypted="ciphertext",
        mfa_recovery_codes='["hash"]',
        created_at=None,
        last_login_at=None,
    )
    payload = user_payload(user)
    assert payload["email"] == "alice@example.com"
    assert payload["mfa_enabled"] is True
    assert "mfa_secret_encrypted" not in payload
    assert "mfa_recovery_codes" not in payload
