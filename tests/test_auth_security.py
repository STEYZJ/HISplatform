from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

PASSWORD = "StrongPass123!"


@pytest.fixture()
def auth_client(isolated_platform, monkeypatch):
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


def _setup_admin(client, password: str = PASSWORD) -> None:
    response = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": password},
    )
    assert response.status_code == 200, response.text


def _login(client, username: str = "admin", password: str = PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_auth_status_includes_password_hint(auth_client):
    response = auth_client.get("/api/auth/status")
    assert response.status_code == 200
    payload = response.json()
    assert "setup_required" in payload
    assert "authenticated" in payload
    assert "user" in payload
    assert payload["password_hint"] == "密码至少 8 位，建议 12 位以上并混合大小写字母、数字和符号"


def test_login_lockout_after_repeated_failures(auth_client):
    _setup_admin(auth_client)
    for index in range(5):
        response = _login(auth_client, password="wrong-password")
        assert response.status_code == 401, f"attempt {index + 1}: {response.text}"

    blocked = _login(auth_client)
    assert blocked.status_code == 429
    payload = blocked.json()
    assert payload["detail"] == "登录尝试过于频繁，请稍后再试"
    retry_after = blocked.headers.get("retry-after")
    assert retry_after is not None
    assert int(retry_after) > 0

    # A different username keeps its own bucket and is not blocked.
    assert _login(auth_client, username="other", password="wrong-password").status_code == 401


def test_successful_login_clears_failures(auth_client):
    _setup_admin(auth_client)
    for _ in range(3):
        assert _login(auth_client, password="wrong-password").status_code == 401
    assert _login(auth_client).status_code == 200

    # The previous 3 failures must be cleared, so 4 more failures still do
    # not lock the account (threshold is 5).
    for _ in range(4):
        assert _login(auth_client, password="wrong-password").status_code == 401
    assert _login(auth_client).status_code == 200


def test_login_lockout_expires(auth_client, monkeypatch):
    from hsi_platform.services import auth as auth_service

    clock = {"now": 10_000.0}
    monkeypatch.setattr(auth_service, "_now", lambda: clock["now"])
    _setup_admin(auth_client)

    for _ in range(5):
        assert _login(auth_client, password="wrong-password").status_code == 401
    blocked = _login(auth_client)
    assert blocked.status_code == 429

    clock["now"] += 15 * 60 + 1
    assert _login(auth_client).status_code == 200


def test_login_failures_expire_outside_window(auth_client, monkeypatch):
    from hsi_platform.services import auth as auth_service

    clock = {"now": 20_000.0}
    monkeypatch.setattr(auth_service, "_now", lambda: clock["now"])
    _setup_admin(auth_client)

    for _ in range(4):
        assert _login(auth_client, password="wrong-password").status_code == 401
    clock["now"] += 15 * 60 + 1
    # Old failures have slid out of the window; this is only the first failure
    # in the new window and the correct password must still succeed.
    assert _login(auth_client, password="wrong-password").status_code == 401
    assert _login(auth_client).status_code == 200


def test_login_payload_rejects_oversized_inputs(auth_client):
    _setup_admin(auth_client)

    assert _login(auth_client, username="a" * 129, password="wrong-password").status_code == 422
    assert _login(auth_client, username="admin", password="x" * 257).status_code == 422
    # Boundary lengths are accepted and still go through normal auth handling.
    assert _login(auth_client, username="u" * 128, password="x" * 256).status_code == 401
    # Empty username keeps the previous 401 behavior instead of validation 422.
    assert _login(auth_client, username="", password="wrong-password").status_code == 401


def test_limiter_never_evicts_active_or_locked_entries_when_full(auth_client, monkeypatch):
    from hsi_platform.services import auth as auth_service

    clock = {"now": 30_000.0}
    monkeypatch.setattr(auth_service, "_now", lambda: clock["now"])
    limiter = auth_service.LoginRateLimiter(max_entries=3)
    monkeypatch.setattr(auth_service, "_login_limiter", limiter)

    # Target has live (not yet locked) failures in all buckets.
    for _ in range(4):
        auth_service.record_login_failure("1.1.1.1", "target")

    # Flood fresh IPs/usernames beyond the table capacity.
    for index in range(100):
        auth_service.record_login_failure(f"2.2.2.{index}", f"flood-{index}")

    # The target's existing key must survive, so its 5th failure still locks it.
    auth_service.record_login_failure("1.1.1.1", "target")
    assert auth_service.check_login_allowed("1.1.1.1", "target") > 0

    # A locked entry must also survive another flood.
    for index in range(100):
        auth_service.record_login_failure(f"3.3.3.{index}", f"more-{index}")
    assert auth_service.check_login_allowed("1.1.1.1", "target") > 0


def test_username_bucket_blocks_same_username_across_ips(auth_client, monkeypatch):
    from hsi_platform.services import auth as auth_service

    monkeypatch.setattr(auth_service, "_now", lambda: 40_000.0)
    auth_service.reset_login_limiter()

    for index in range(5):
        auth_service.record_login_failure(f"10.0.0.{index + 1}", "victim")

    # Each IP only saw one failure, but the shared username bucket locked.
    assert auth_service.check_login_allowed("10.0.0.99", "victim") > 0
    # Another username from one of those IPs is still allowed.
    assert auth_service.check_login_allowed("10.0.0.1", "other") == 0


def test_ip_bucket_limits_password_spraying_and_expires(auth_client, monkeypatch):
    from hsi_platform.services import auth as auth_service

    clock = {"now": 50_000.0}
    monkeypatch.setattr(auth_service, "_now", lambda: clock["now"])
    auth_service.reset_login_limiter()

    for index in range(20):
        auth_service.record_login_failure("192.0.2.10", f"user-{index}")

    # Per-username and (ip, username) buckets saw one failure each; the IP
    # bucket locks the whole source, including fresh usernames.
    assert auth_service.check_login_allowed("192.0.2.10", "fresh-user") > 0
    assert auth_service.check_login_allowed("192.0.2.11", "user-0") == 0

    clock["now"] += 15 * 60 + 1
    assert auth_service.check_login_allowed("192.0.2.10", "fresh-user") == 0


def test_zero_thresholds_disable_individual_buckets(auth_client, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services import auth as auth_service

    monkeypatch.setattr(auth_service, "_now", lambda: 60_000.0)

    monkeypatch.setenv("HISPLATFORM_LOGIN_IP_MAX_FAILURES", "0")
    reset_settings_cache()
    auth_service.reset_login_limiter()
    for index in range(25):
        auth_service.record_login_failure("198.51.100.7", f"spray-{index}")
    assert auth_service.check_login_allowed("198.51.100.7", "fresh-user") == 0

    monkeypatch.setenv("HISPLATFORM_LOGIN_IP_MAX_FAILURES", "20")
    monkeypatch.setenv("HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES", "0")
    reset_settings_cache()
    auth_service.reset_login_limiter()
    for index in range(5):
        auth_service.record_login_failure(f"203.0.113.{index + 1}", "rotated")
    assert auth_service.check_login_allowed("203.0.113.99", "rotated") == 0

    # login_max_failures=0 keeps the legacy "disable login rate limiting" switch.
    monkeypatch.setenv("HISPLATFORM_LOGIN_MAX_FAILURES", "0")
    reset_settings_cache()
    auth_service.reset_login_limiter()
    for _ in range(10):
        auth_service.record_login_failure("198.51.100.8", "anyone")
    assert auth_service.check_login_allowed("198.51.100.8", "anyone") == 0


def _read_last_seen():
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import UserSession

    session = get_session_factory()()
    try:
        record = session.scalar(select(UserSession).order_by(UserSession.id))
        assert record is not None
        return record.last_seen_at
    finally:
        session.close()


def _write_last_seen(value: datetime) -> None:
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import UserSession

    session = get_session_factory()()
    try:
        record = session.scalar(select(UserSession).order_by(UserSession.id))
        assert record is not None
        record.last_seen_at = value
        session.commit()
    finally:
        session.close()


def test_last_seen_is_throttled(auth_client):
    _setup_admin(auth_client)

    old_time = datetime.now(timezone.utc) - timedelta(hours=1)
    _write_last_seen(old_time)
    before = _read_last_seen()

    me = auth_client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    after_first = _read_last_seen()
    assert after_first > before
    assert after_first >= datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)

    # A request right after the update must not write last_seen_at again.
    me_again = auth_client.get("/api/auth/me")
    assert me_again.status_code == 200, me_again.text
    after_second = _read_last_seen()
    assert after_second == after_first


def test_storage_disk_levels_and_warnings(isolated_platform, monkeypatch):
    from fastapi.testclient import TestClient

    from hsi_platform.api import system as system_api
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    cases = [
        (1000, 500, "ok", 50.0, None),
        (1000, 850, "warning", 85.0, "磁盘空间不足：已使用 85.0%（剩余 150 B），建议尽快清理"),
        (1000, 950, "critical", 95.0, "磁盘空间严重不足：已使用 95.0%（剩余 50 B），请立即清理或迁移数据"),
        (0, 0, "ok", 0.0, None),
    ]
    with TestClient(app) as client:
        for total, used, level, percent, expected_warning in cases:
            monkeypatch.setattr(
                system_api.shutil,
                "disk_usage",
                lambda _path, t=total, u=used: SimpleNamespace(total=t, used=u, free=t - u),
            )
            response = client.get("/api/system")
            assert response.status_code == 200, response.text
            storage = response.json()["storage"]
            disk = storage["disk"]
            assert disk["total"] == total
            assert disk["used"] == used
            assert disk["free"] == total - used
            assert disk["percent_used"] == percent
            assert disk["level"] == level
            assert disk["warn_threshold_percent"] == 85
            assert disk["critical_threshold_percent"] == 95
            if expected_warning is None:
                assert storage["warnings"] == []
            else:
                assert storage["warnings"] == [expected_warning]

            dashboard = client.get("/api/dashboard")
            assert dashboard.status_code == 200, dashboard.text
            assert dashboard.json()["storage"]["disk"]["level"] == level
            assert dashboard.json()["storage"]["warnings"] == storage["warnings"]

            raw_storage = client.get("/api/storage")
            assert raw_storage.status_code == 200, raw_storage.text
            raw_payload = raw_storage.json()
            assert raw_payload["disk"]["level"] == level
            assert raw_payload["warnings"] == storage["warnings"]
            assert "backend" in raw_payload
            assert "database_bytes" in raw_payload
            assert "paths" in raw_payload
