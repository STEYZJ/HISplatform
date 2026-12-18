from __future__ import annotations

import json
import logging
import re
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from hsi_platform.db import get_session_factory
from hsi_platform.models import AuditEvent, Run


DEFAULT_ENV = {
    "AUTH_DISABLED": "1",
    "RATE_LIMIT_ENABLED": "0",
    "METRICS_ENABLED": "1",
    "METRICS_TOKEN": "",
    "SECURITY_HEADERS_ENABLED": "1",
    "HSTS_ENABLED": "1",
    "TRUSTED_PROXIES": "",
    "ALERT_WEBHOOK_URL": "",
    "ALERT_MIN_INTERVAL_SECONDS": "300",
    "ALERT_CHECK_INTERVAL_SECONDS": "60",
    "LOG_JSON": "0",
    "ACCESS_LOG_ENABLED": "1",
    "API_HOST": "127.0.0.1",
    "AUTH_COOKIE_SECURE": "0",
}


def _client(monkeypatch, *, client_addr=("testclient", 50000), **env):
    from hsi_platform.config import get_settings, reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services.observability import configure_logging, reset_metrics
    from hsi_platform.services.rate_limit import reset_rate_limiter

    values = dict(DEFAULT_ENV)
    values.update({key: str(value) for key, value in env.items()})
    for key, value in values.items():
        monkeypatch.setenv(f"HISPLATFORM_{key}", value)
    reset_settings_cache()
    reset_rate_limiter()
    reset_metrics()
    configure_logging(get_settings())
    app = create_app(start_scheduler=False)
    return TestClient(app, client=client_addr)


def _client_error_events() -> list[AuditEvent]:
    session = get_session_factory()()
    try:
        return list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.kind == "client_error")
                .order_by(AuditEvent.id)
            ).all()
        )
    finally:
        session.close()


def test_security_headers_csp_hsts_and_request_id(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings, reset_settings_cache
    from hsi_platform.services.observability import build_security_headers

    with _client(monkeypatch, TRUSTED_PROXIES="127.0.0.1", client_addr=("127.0.0.1", 50000)) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "SAMEORIGIN"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
        assert response.headers["cross-origin-opener-policy"] == "same-origin"
        csp = response.headers["content-security-policy"]
        assert "default-src 'self'" in csp
        assert "object-src 'none'" in csp
        assert "strict-transport-security" not in response.headers
        generated_id = response.headers["x-request-id"]
        assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", generated_id)
        assert response.json()["request_id"] == generated_id

        accepted_id = "req-123_abc.XYZ"
        https_response = client.get(
            "/api/health",
            headers={
                "X-Request-ID": accepted_id,
                "X-Forwarded-Proto": "https",
            },
        )
        assert https_response.status_code == 200
        assert https_response.headers["x-request-id"] == accepted_id
        assert https_response.json()["request_id"] == accepted_id
        assert (
            https_response.headers["strict-transport-security"]
            == "max-age=31536000; includeSubDomains"
        )

        invalid = client.get("/api/health", headers={"X-Request-ID": "bad id!!"})
        assert invalid.status_code == 200
        invalid_id = invalid.headers["x-request-id"]
        assert invalid_id != "bad id!!"
        assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", invalid_id)
        assert invalid.json()["request_id"] == invalid_id

    settings = get_settings()
    https_headers = dict(build_security_headers(settings, "/api/health", scheme="https"))
    assert https_headers[b"strict-transport-security"] == b"max-age=31536000; includeSubDomains"
    orca_root = dict(build_security_headers(settings, "/orca"))
    orca_child = dict(build_security_headers(settings, "/orca/web-index.html"))
    assert b"content-security-policy" not in orca_root
    assert b"content-security-policy" not in orca_child
    docs_headers = dict(build_security_headers(settings, "/api/docs"))
    assert b"content-security-policy" not in docs_headers

    with _client(monkeypatch, SECURITY_HEADERS_ENABLED="0", HSTS_ENABLED="1") as client:
        disabled = client.get(
            "/api/health",
            headers={"X-Forwarded-Proto": "https", "X-Request-ID": "still-tracked"},
        )
        assert disabled.status_code == 200
        assert "x-content-type-options" not in disabled.headers
        assert "content-security-policy" not in disabled.headers
        assert "strict-transport-security" not in disabled.headers
        assert disabled.headers["x-request-id"] == "still-tracked"

    with _client(monkeypatch, SECURITY_HEADERS_ENABLED="1", HSTS_ENABLED="0") as client:
        no_hsts = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        assert no_hsts.status_code == 200
        assert "content-security-policy" in no_hsts.headers
        assert "strict-transport-security" not in no_hsts.headers
    reset_settings_cache()


def test_trusted_proxy_client_ip_only_applies_when_configured(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings, reset_settings_cache
    from hsi_platform.services.observability import resolve_client_ip

    with _client(
        monkeypatch,
        TRUSTED_PROXIES="",
        client_addr=("127.0.0.1", 50000),
    ) as client:
        response = client.post(
            "/api/client-errors",
            json={"message": "forged"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert response.status_code == 200
    assert _client_error_events()[-1].ip_address == "127.0.0.1"

    with _client(
        monkeypatch,
        TRUSTED_PROXIES="127.0.0.1,10.0.0.1",
        client_addr=("127.0.0.1", 50001),
    ) as client:
        assert client.post(
            "/api/client-errors",
            json={"message": "xff"},
            headers={"X-Forwarded-For": "203.0.113.20, 10.0.0.1"},
        ).status_code == 200
        # 客户端伪造最左侧条目不会生效：从右向左跳过可信代理后取 203.0.113.20。
        assert client.post(
            "/api/client-errors",
            json={"message": "forged-left"},
            headers={"X-Forwarded-For": "127.0.0.1, 203.0.113.20, 10.0.0.1"},
        ).status_code == 200
        assert client.post(
            "/api/client-errors",
            json={"message": "xri"},
            headers={"X-Real-IP": "198.51.100.9"},
        ).status_code == 200
        assert client.post(
            "/api/client-errors",
            json={"message": "rightmost-valid"},
            headers={"X-Forwarded-For": "not-an-ip, 203.0.113.30"},
        ).status_code == 200
    events = _client_error_events()
    assert events[-4].ip_address == "203.0.113.20"
    assert events[-3].ip_address == "203.0.113.20"
    assert events[-2].ip_address == "198.51.100.9"
    assert events[-1].ip_address == "203.0.113.30"

    # 非可信来源伪造 XFF 不得生效。
    with _client(
        monkeypatch,
        TRUSTED_PROXIES="127.0.0.1",
        client_addr=("198.51.100.1", 50002),
    ) as client:
        assert client.post(
            "/api/client-errors",
            json={"message": "untrusted"},
            headers={"X-Forwarded-For": "203.0.113.40"},
        ).status_code == 200
    assert _client_error_events()[-1].ip_address == "198.51.100.1"

    settings = SimpleNamespace(trusted_proxies="10.0.0.0/8")
    resolved = resolve_client_ip(
        "10.1.2.3",
        lambda name: {"x-forwarded-for": "198.51.100.77"}.get(name, ""),
        settings,
    )
    assert resolved == "198.51.100.77"
    assert resolve_client_ip(
        "10.1.2.3",
        lambda name: {"x-forwarded-for": "203.0.113.99, 198.51.100.77, 10.2.3.4"}.get(name, ""),
        settings,
    ) == "198.51.100.77"
    assert resolve_client_ip(
        "192.0.2.1",
        lambda name: {"x-forwarded-for": "198.51.100.77"}.get(name, ""),
        settings,
    ) == "192.0.2.1"
    reset_settings_cache()


def test_client_errors_writes_single_truncated_audit(isolated_platform, monkeypatch):
    with _client(monkeypatch) as client:
        response = client.post(
            "/api/client-errors",
            json={
                "message": "前端渲染错误",
                "stack": "s" * 9000,
                "component_stack": "c" * 9000,
                "url": "https://example.test/" + "u" * 600,
            },
            headers={"X-Request-ID": "client-error-req"},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["ok"] is True
        assert payload["request_id"] == "client-error-req"

    events = _client_error_events()
    assert len(events) == 1
    event = events[0]
    assert event.method == "POST"
    assert event.path == "/api/client-errors"
    assert event.status_code == 200
    assert event.entity_type == "client"
    assert event.message == "client_error"
    assert event.actor_id is None
    assert len(event.detail) <= 4000
    detail = json.loads(event.detail)
    assert detail["message"] == "前端渲染错误"
    assert detail["truncated"] is True
    assert len(detail["stack"]) <= 8000
    assert len(detail["component_stack"]) <= 8000
    assert len(detail["url"]) <= 500


def test_system_security_section_and_warnings(isolated_platform, monkeypatch):
    from hsi_platform.services import observability as obs

    monkeypatch.setattr(
        obs.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, used=500, free=500),
    )
    with _client(monkeypatch) as client:
        response = client.get("/api/system")
        assert response.status_code == 200, response.text
        security = response.json()["security"]
        assert security["api_host"] == "127.0.0.1"
        assert security["auth_disabled"] is True
        assert security["cookie_secure"] is False
        assert security["security_headers_enabled"] is True
        assert security["csp_enabled"] is True
        assert security["trusted_proxies_configured"] is False
        assert security["metrics_enabled"] is True
        assert security["metrics_token_configured"] is False
        warnings = security["warnings"]
        assert isinstance(warnings, list) and warnings
        assert any("认证" in item for item in warnings)
        assert any("Secure" in item for item in warnings)
        assert any("限流" in item for item in warnings)
        assert any("host" in item for item in warnings)

    with _client(
        monkeypatch,
        API_HOST="0.0.0.0",
        TRUSTED_PROXIES="127.0.0.1",
        METRICS_TOKEN="",
        RATE_LIMIT_ENABLED="1",
    ) as client:
        response = client.get("/api/system")
        assert response.status_code == 200
        security = response.json()["security"]
        assert security["api_host"] == "0.0.0.0"
        assert security["trusted_proxies_configured"] is True
        assert security["metrics_token_configured"] is False
        warnings = security["warnings"]
        assert any("0.0.0.0" in item for item in warnings)
        assert any("Cookie" in item for item in warnings)
        assert any("METRICS_TOKEN" in item for item in warnings)


def test_health_detailed_and_failure_modes(isolated_platform, monkeypatch):
    from hsi_platform.services import observability as obs

    monkeypatch.setattr(
        obs.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, used=500, free=500),
    )
    session = get_session_factory()()
    try:
        session.add(Run(name="queued health", status="queued"))
        session.commit()
    finally:
        session.close()

    with _client(monkeypatch) as client:
        response = client.get("/api/health/detailed", headers={"X-Request-ID": "health-detail"})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["request_id"] == "health-detail"
        assert payload["ok"] is True
        checks = payload["checks"]
        assert checks["database"]["ok"] is True
        assert checks["object_store"]["ok"] is True
        assert checks["scheduler"]["running"] is False
        assert checks["scheduler"]["running_runs"] == 0
        assert checks["scheduler"]["queued_runs"] == 1
        assert checks["disk"]["level"] == "ok"
        assert checks["disk"]["ok"] is True

        with monkeypatch.context() as nested:
            nested.setattr(
                obs.shutil,
                "disk_usage",
                lambda _path: SimpleNamespace(total=1000, used=990, free=10),
            )
            critical = client.get("/api/health/detailed")
            assert critical.status_code == 200
            assert critical.json()["ok"] is False
            assert critical.json()["checks"]["disk"]["level"] == "critical"

        with monkeypatch.context() as nested:
            def _broken_session_factory():
                raise RuntimeError("database down")

            nested.setattr(obs, "get_session_factory", _broken_session_factory)
            broken = client.get("/api/health/detailed")
            assert broken.status_code == 200
            broken_payload = broken.json()
            assert broken_payload["ok"] is False
            assert broken_payload["checks"]["database"]["ok"] is False
            assert "RuntimeError" in broken_payload["checks"]["database"]["detail"]
            assert "database down" not in broken_payload["checks"]["database"]["detail"]


def test_metrics_endpoint_auth_content_and_degradation(isolated_platform, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services import observability as obs

    monkeypatch.setattr(
        obs.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, used=500, free=500),
    )
    with _client(monkeypatch, METRICS_TOKEN="metrics-secret") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/runs/987654").status_code == 404

        assert client.get("/metrics").status_code == 401
        assert client.get("/metrics", params={"token": "metrics-secret"}).status_code == 401
        assert (
            client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code
            == 401
        )

        response = client.get(
            "/metrics", headers={"Authorization": "Bearer metrics-secret"}
        )
        assert response.status_code == 200
        assert (
            response.headers["content-type"]
            == "text/plain; version=0.0.4; charset=utf-8"
        )
        text = response.text
        for expected in (
            'hsi_http_requests_total{method="GET",path_group="/api/health",status="200"} 1',
            'hsi_http_requests_total{method="GET",path_group="/api/runs/:id"',
            'hsi_http_request_duration_seconds_sum{method="GET",path_group="/api/health"}',
            'hsi_http_request_duration_seconds_count{method="GET",path_group="/api/health"} 1',
            "hsi_uptime_seconds ",
            "hsi_process_resident_memory_bytes ",
            'hsi_db_runs{status="queued"} 0',
            "hsi_storage_objects 0",
            "hsi_storage_bytes 0",
            "hsi_disk_free_bytes 500",
            "hsi_disk_used_percent 50",
            'hsi_disk_level{level="ok"} 1',
            "hsi_object_store_ready 1",
            "hsi_queue_running 0",
            "hsi_queue_queued 0",
        ):
            assert expected in text, expected
        assert "metrics-secret" not in text
        assert client.get(
            "/metrics", headers={"Authorization": "Bearer metrics-secret"}
        ).status_code == 200

        # 数据库异常时指标接口仍返回 200，并标记数据库不可用。
        with monkeypatch.context() as nested:
            def _broken_session_factory():
                raise RuntimeError("metrics db down")

            nested.setattr(obs, "get_session_factory", _broken_session_factory)
            degraded = client.get(
                "/metrics", headers={"Authorization": "Bearer metrics-secret"}
            )
            assert degraded.status_code == 200
            assert "hsi_db_available 0" in degraded.text
            assert "hsi_http_requests_total" in degraded.text

    with _client(monkeypatch, METRICS_ENABLED="0", METRICS_TOKEN="") as client:
        assert client.get("/metrics").status_code == 404

    # 未配置 token 时仅允许 loopback 访问。
    with _client(
        monkeypatch,
        METRICS_ENABLED="1",
        METRICS_TOKEN="",
        client_addr=("127.0.0.1", 50010),
    ) as client:
        assert client.get("/metrics").status_code == 200
    with _client(
        monkeypatch,
        METRICS_ENABLED="1",
        METRICS_TOKEN="",
        client_addr=("203.0.113.5", 50011),
    ) as client:
        assert client.get("/metrics").status_code == 403
    reset_settings_cache()


def test_alert_webhook_payload_throttle_and_failure(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings, reset_settings_cache
    from hsi_platform.services import observability as obs

    monkeypatch.setattr(
        obs.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000, used=990, free=10),
    )
    clock = {"now": 100.0}
    monkeypatch.setattr(obs, "_now", lambda: clock["now"])
    obs.reset_alert_throttle()

    captured: list[tuple[str, dict, float]] = []
    response = SimpleNamespace(status_code=200)

    def fake_post(url, json=None, timeout=None):
        captured.append((url, json, timeout))
        return response

    monkeypatch.setattr(obs.httpx, "post", fake_post)
    try:
        with _client(
            monkeypatch,
            ALERT_WEBHOOK_URL="https://alerts.example.test/hook",
            ALERT_MIN_INTERVAL_SECONDS="300",
        ) as client:
            assert client.get("/api/health").status_code == 200
        settings = get_settings()
        alerts = obs.run_alert_check(settings)
        assert any(alert["type"] == "disk" and alert["level"] == "critical" for alert in alerts)
        assert len(captured) == 1
        url, payload, timeout = captured[0]
        assert url == "https://alerts.example.test/hook"
        assert timeout == 5
        assert {
            "type",
            "level",
            "title",
            "message",
            "timestamp",
            "details",
        }.issubset(payload.keys())
        assert payload["type"] == "disk"
        assert payload["level"] == "critical"
        assert payload["details"]["percent_used"] == 99.0

        # 同一 key 在节流窗口内不重复发送，但检查结果照常返回。
        alerts_again = obs.run_alert_check(settings)
        assert any(alert["type"] == "disk" for alert in alerts_again)
        assert len(captured) == 1

        clock["now"] += 301
        obs.run_alert_check(settings)
        assert len(captured) == 2

        # Webhook 发送失败只记录警告，不抛出异常。
        clock["now"] += 301
        monkeypatch.setattr(
            obs.httpx,
            "post",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("webhook down")),
        )
        assert obs.run_alert_check(settings)

        # 空 URL 不发起任何外部请求。
        obs.reset_alert_throttle()
        monkeypatch.setenv("HISPLATFORM_ALERT_WEBHOOK_URL", "")
        reset_settings_cache()
        calls = {"count": 0}

        def should_not_be_called(*args, **kwargs):
            calls["count"] += 1
            return response

        monkeypatch.setattr(obs.httpx, "post", should_not_be_called)
        empty_settings = get_settings()
        alerts_no_url = obs.run_alert_check(empty_settings)
        assert any(alert["type"] == "disk" for alert in alerts_no_url)
        assert calls["count"] == 0
    finally:
        obs.reset_alert_throttle()


def test_access_log_json_and_single_handler(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings, reset_settings_cache
    from hsi_platform.services import observability as obs

    records: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    access_logger = logging.getLogger("hsi_platform.access")
    capture = Capture()
    access_logger.addHandler(capture)
    try:
        with _client(monkeypatch, LOG_JSON="1") as client:
            response = client.get(
                "/api/health",
                params={"token": "must-not-be-logged"},
                headers={"X-Request-ID": "log-json-1"},
            )
            assert response.status_code == 200
        access_records = [record for record in records if record.name == "hsi_platform.access"]
        assert access_records
        line = access_records[-1].getMessage()
        payload = json.loads(line)
        assert payload["method"] == "GET"
        assert payload["path"] == "/api/health"
        assert payload["status"] == 200
        assert payload["request_id"] == "log-json-1"
        assert "timestamp" in payload and "level" in payload
        assert "must-not-be-logged" not in line

        hsi_logger = logging.getLogger("hsi_platform")
        json_handlers = [
            handler for handler in hsi_logger.handlers if getattr(handler, "_hsi_json_handler", False)
        ]
        assert len(json_handlers) == 1
        assert isinstance(json_handlers[0].formatter, obs.JsonLogFormatter)
        # 重复配置不得叠加 handler。
        obs.configure_logging(get_settings())
        json_handlers = [
            handler for handler in hsi_logger.handlers if getattr(handler, "_hsi_json_handler", False)
        ]
        assert len(json_handlers) == 1
    finally:
        access_logger.removeHandler(capture)
        monkeypatch.setenv("HISPLATFORM_LOG_JSON", "0")
        reset_settings_cache()
        obs.configure_logging(get_settings())
