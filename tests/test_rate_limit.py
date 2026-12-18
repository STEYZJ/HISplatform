from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient


DEFAULT_ENV = {
    "AUTH_DISABLED": "1",
    "RATE_LIMIT_ENABLED": "1",
    "API_RATE_LIMIT_PER_MINUTE": "600",
    "HEAVY_RATE_LIMIT_PER_MINUTE": "60",
    "UPLOAD_RATE_LIMIT_PER_MINUTE": "30",
    "TRUSTED_PROXIES": "",
    "METRICS_ENABLED": "1",
    "METRICS_TOKEN": "",
    "AUTH_COOKIE_NAME": "hsi_session",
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


def _assert_rate_headers(response, limit: int, remaining: int | None = None):
    assert response.headers["x-ratelimit-limit"] == str(limit)
    if remaining is not None:
        assert response.headers["x-ratelimit-remaining"] == str(remaining)
    assert int(response.headers["x-ratelimit-reset"]) >= 1


def test_general_rate_limit_returns_429_and_can_reset(isolated_platform, monkeypatch):
    from hsi_platform.services.rate_limit import reset_rate_limiter

    url = "/api/meta/training-schema"
    with _client(monkeypatch, API_RATE_LIMIT_PER_MINUTE="2") as client:
        first = client.get(url)
        assert first.status_code == 200
        _assert_rate_headers(first, 2, 1)

        second = client.get(url)
        assert second.status_code == 200
        _assert_rate_headers(second, 2, 0)

        blocked = client.get(url)
        assert blocked.status_code == 429
        assert blocked.json() == {"detail": "请求过于频繁，请稍后再试"}
        assert int(blocked.headers["retry-after"]) >= 1
        _assert_rate_headers(blocked, 2, 0)

        reset_rate_limiter()
        recovered = client.get(url)
        assert recovered.status_code == 200


def test_exempt_paths_and_non_api_paths_are_not_limited(isolated_platform, monkeypatch):
    with _client(
        monkeypatch,
        API_RATE_LIMIT_PER_MINUTE="2",
        HEAVY_RATE_LIMIT_PER_MINUTE="1",
        UPLOAD_RATE_LIMIT_PER_MINUTE="1",
        client_addr=("127.0.0.1", 50020),
    ) as client:
        for _ in range(3):
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/auth/status").status_code == 200
            # /metrics 不属于 /api/，不参与通用限流。
            assert client.get("/metrics").status_code == 200
        # /api/health/detailed 保留通用限流，并消耗 general 桶。
        assert client.get("/api/health/detailed").status_code == 200
        assert client.get("/api/meta/training-schema").status_code == 200
        assert client.get("/api/meta/training-schema").status_code == 429


def test_heavy_bucket_limits_writes_but_not_reads(isolated_platform, monkeypatch):
    with _client(
        monkeypatch,
        API_RATE_LIMIT_PER_MINUTE="100",
        HEAVY_RATE_LIMIT_PER_MINUTE="2",
        UPLOAD_RATE_LIMIT_PER_MINUTE="100",
    ) as client:
        first = client.post("/api/client-errors", json={"message": "one"})
        assert first.status_code == 200
        _assert_rate_headers(first, 2, 1)
        second = client.post("/api/client-errors", json={"message": "two"})
        assert second.status_code == 200
        _assert_rate_headers(second, 2, 0)

        blocked = client.post("/api/client-errors", json={"message": "three"})
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "请求过于频繁，请稍后再试"
        assert int(blocked.headers["retry-after"]) > 0
        _assert_rate_headers(blocked, 2, 0)

        # heavy 桶独立，GET 读取仍由 general 桶放行。
        read = client.get("/api/meta/training-schema")
        assert read.status_code == 200


def test_upload_bucket_is_independent(isolated_platform, monkeypatch):
    with _client(
        monkeypatch,
        API_RATE_LIMIT_PER_MINUTE="100",
        HEAVY_RATE_LIMIT_PER_MINUTE="100",
        UPLOAD_RATE_LIMIT_PER_MINUTE="1",
    ) as client:
        first = client.post("/api/datasets/upload")
        assert first.status_code != 429
        blocked = client.post("/api/datasets/upload")
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "请求过于频繁，请稍后再试"
        assert int(blocked.headers["retry-after"]) > 0
        _assert_rate_headers(blocked, 1, 0)

        # upload 桶超限不影响普通写请求。
        normal_write = client.post("/api/client-errors", json={"message": "still ok"})
        assert normal_write.status_code == 200


def test_identity_uses_verified_client_ip_not_unverified_tokens(isolated_platform, monkeypatch):
    url = "/api/meta/training-schema"
    with _client(monkeypatch, API_RATE_LIMIT_PER_MINUTE="1") as client:
        assert client.get(url, headers={"Cookie": "hsi_session=token-a"}).status_code == 200
        # 未验证的随机 Cookie/Bearer 不会成为新身份桶，仍命中同一客户端 IP 桶。
        assert client.get(url, headers={"Cookie": "hsi_session=token-b"}).status_code == 429
        assert client.get(
            url, headers={"Authorization": "Bearer token-c"}
        ).status_code == 429
        assert client.get(url).status_code == 429

    with _client(
        monkeypatch,
        API_RATE_LIMIT_PER_MINUTE="1",
        TRUSTED_PROXIES="127.0.0.1",
        client_addr=("127.0.0.1", 50030),
    ) as client:
        assert client.get(
            url, headers={"X-Forwarded-For": "203.0.113.1"}
        ).status_code == 200
        assert client.get(
            url, headers={"X-Forwarded-For": "203.0.113.2"}
        ).status_code == 200
        assert client.get(
            url, headers={"X-Forwarded-For": "203.0.113.1"}
        ).status_code == 429


def test_trusted_proxy_controls_ip_bucket_and_forged_xff_ignored(isolated_platform, monkeypatch):
    url = "/api/meta/training-schema"
    with _client(
        monkeypatch,
        API_RATE_LIMIT_PER_MINUTE="1",
        TRUSTED_PROXIES="127.0.0.1",
        client_addr=("127.0.0.1", 50040),
    ) as client:
        assert client.get(url, headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        # 左侧伪造条目不会改变真实客户端 IP（取最右非可信地址）。
        assert client.get(
            url, headers={"X-Forwarded-For": "127.0.0.1, 203.0.113.1"}
        ).status_code == 429
        assert client.get(url, headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200

    with _client(
        monkeypatch,
        API_RATE_LIMIT_PER_MINUTE="1",
        TRUSTED_PROXIES="",
        client_addr=("127.0.0.1", 50041),
    ) as client:
        assert client.get(url, headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        # 未配置 trusted_proxies 时伪造的新 XFF 不改变身份，仍命中同一 IP 桶。
        assert client.get(url, headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 429


def test_rate_limit_can_be_disabled_via_env_or_settings_attribute(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings, reset_settings_cache

    url = "/api/meta/training-schema"
    with _client(monkeypatch, API_RATE_LIMIT_PER_MINUTE="1") as client:
        assert client.get(url).status_code == 200
        assert client.get(url).status_code == 429

        monkeypatch.setenv("HISPLATFORM_RATE_LIMIT_ENABLED", "0")
        reset_settings_cache()
        for _ in range(3):
            assert client.get(url).status_code == 200

    with _client(monkeypatch, API_RATE_LIMIT_PER_MINUTE="1") as client:
        settings = get_settings()
        # pydantic-settings 默认允许直接赋值，测试也可通过 monkeypatch 修改属性。
        monkeypatch.setattr(settings, "rate_limit_enabled", False)
        for _ in range(3):
            assert client.get(url).status_code == 200


def test_sliding_window_expires_entries():
    from hsi_platform.services.rate_limit import SlidingWindowRateLimiter

    limiter = SlidingWindowRateLimiter(window_seconds=60)
    settings = SimpleNamespace(
        rate_limit_enabled=True,
        api_rate_limit_per_minute=1,
        heavy_rate_limit_per_minute=10,
        upload_rate_limit_per_minute=10,
        auth_cookie_name="hsi_session",
    )
    allowed = limiter.check_and_consume("ip:1.2.3.4", "GET", "/api/runs", settings, now=1000.0)
    assert allowed.allowed is True
    blocked = limiter.check_and_consume("ip:1.2.3.4", "GET", "/api/runs", settings, now=1001.0)
    assert blocked.allowed is False
    assert blocked.bucket == "general"
    assert blocked.reset_seconds == 59
    expired = limiter.check_and_consume("ip:1.2.3.4", "GET", "/api/runs", settings, now=1061.0)
    assert expired.allowed is True
