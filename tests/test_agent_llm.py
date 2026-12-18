from __future__ import annotations

import json
import stat
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

PASSWORD = "StrongPass123!"


@pytest.fixture(autouse=True)
def _allow_test_llm_hosts(monkeypatch):
    monkeypatch.setenv(
        "HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS",
        "llm.example.com,llm.example,proxy.example,example.com",
    )


class FakeResponse:
    def __init__(self, *, status_code=200, payload=None, text=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self._text = text
        self.headers = headers or {}

    @property
    def text(self):
        if self._text is not None:
            return self._text
        return json.dumps(self._payload if self._payload is not None else {}, ensure_ascii=False)

    def json(self):
        if self._payload is None:
            raise ValueError("no json payload")
        return self._payload


class FakeClient:
    def __init__(self, *, response=None, exc=None, calls=None, init_kwargs=None):
        self.response = response
        self.exc = exc
        self.calls = calls if calls is not None else []
        self.init_kwargs = init_kwargs or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def post(self, url, headers=None, json=None):
        self.calls.append({"url": url, "headers": headers, "json": json})
        if self.exc is not None:
            raise self.exc
        return self.response


def _patch_httpx(monkeypatch, *, response=None, exc=None):
    from hsi_platform.services.agent import llm_client

    calls = []
    holder = {"init_kwargs": {}}

    class Client(FakeClient):
        def __init__(self, *args, **kwargs):
            holder["init_kwargs"] = kwargs
            super().__init__(response=response, exc=exc, calls=calls)

    monkeypatch.setattr(llm_client.httpx, "Client", Client)
    return calls, holder


def _create_user(session, username="alice", role="researcher", display_name=None):
    from hsi_platform.models import User

    user = User(
        username=username,
        display_name=display_name or username.title(),
        password_hash="x",
        role=role,
        is_active=True,
    )
    session.add(user)
    session.commit()
    return user


def _add_event(
    session,
    *,
    user_id,
    created_at,
    total_cost=0.0,
    prompt_tokens=0,
    completion_tokens=0,
    total_tokens=0,
    status="ok",
    currency="CNY",
    operation="workflow:paper",
    provider="deepseek",
    model="deepseek-chat",
    task_id=None,
):
    from hsi_platform.models import AgentUsageEvent

    event = AgentUsageEvent(
        user_id=user_id,
        task_id=task_id,
        provider=provider,
        model=model,
        operation=operation,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        input_cost=0.0,
        output_cost=0.0,
        total_cost=total_cost,
        currency=currency,
        price_input_per_million=2.0,
        price_output_per_million=8.0,
        status=status,
        error="boom" if status == "failed" else "",
        request_id="",
        meta_json="{}",
        created_at=created_at,
    )
    session.add(event)
    session.commit()
    return event


@pytest.fixture()
def api_auth(isolated_platform, monkeypatch):
    from fastapi.testclient import TestClient

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    reset_settings_cache()
    app = create_app(start_scheduler=False)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        reset_settings_cache()


def _setup_admin(client):
    response = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


def _login(client, username="admin", password=PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_crypto_key_file_permissions_and_roundtrip(isolated_platform, monkeypatch):
    from hsi_platform.services.agent.llm_config import (
        decrypt_api_key,
        encrypt_api_key,
        mask_key,
    )

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    plain = "sk-super-secret-1234"
    encrypted = encrypt_api_key(plain)
    assert encrypted != plain
    assert plain not in encrypted
    assert decrypt_api_key(encrypted) == plain

    key_file = isolated_platform / "var" / "agent-llm.key"
    assert key_file.is_file()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert plain not in key_file.read_text(encoding="utf-8", errors="ignore")

    with pytest.raises(ValueError) as excinfo:
        decrypt_api_key("this-is-not-a-valid-fernet-token")
    assert "解密失败" in str(excinfo.value)

    assert mask_key("ab12") == "****ab12"
    assert mask_key("") == ""

    # 环境变量优先，可用于多实例共享密钥。
    monkeypatch.setenv("HISPLATFORM_AGENT_SECRET_KEY", "shared-secret")
    token_a = encrypt_api_key(plain)
    assert decrypt_api_key(token_a) == plain


def test_config_upsert_masked_preserve_validation_delete(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.agent.llm_config import (
        config_payload,
        delete_config,
        get_config,
        month_bounds,
        upsert_config,
    )

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    session = get_session_factory()()
    try:
        user = _create_user(session, "alice")
        empty_payload = config_payload(None)
        assert empty_payload["configured"] is False
        assert empty_payload["has_api_key"] is False
        assert [p["id"] for p in empty_payload["providers"]] == [
            "deepseek",
            "openai",
            "anthropic",
            "google",
            "moonshot",
            "qwen",
            "zhipu",
            "custom",
        ]
        assert all("suggested_prices" in item for item in empty_payload["providers"])
        assert "providers" not in config_payload(None, include_providers=False)

        api_key = "sk-test-secret-1234"
        config = upsert_config(
            session,
            user.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": api_key,
            },
        )
        assert config.base_url == "https://api.deepseek.com/v1"
        assert config.currency == "CNY"
        assert config.api_key_last4 == "1234"
        assert config.api_key_encrypted != api_key
        assert config.enabled is True
        first_encrypted = config.api_key_encrypted

        payload = config_payload(config)
        assert payload["configured"] is True
        assert payload["has_api_key"] is True
        assert payload["api_key_masked"] == "****1234"
        assert payload["api_key_last4"] == "1234"
        assert payload["providers"]
        serialized = json.dumps(payload, ensure_ascii=False)
        assert api_key not in serialized
        assert first_encrypted not in serialized
        assert "api_key_encrypted" not in payload

        # api_key 留空/省略时保留旧密钥。
        updated = upsert_config(
            session,
            user.id,
            {
                "model": "deepseek-reasoner",
                "api_key": "",
                "input_price_per_million": 1.5,
                "output_price_per_million": 2.0,
                "monthly_budget": 10,
            },
        )
        assert updated.api_key_encrypted == first_encrypted
        assert updated.api_key_last4 == "1234"
        assert updated.model == "deepseek-reasoner"
        assert updated.input_price_per_million == 1.5
        assert updated.output_price_per_million == 2.0
        assert updated.monthly_budget == 10.0
        assert updated.base_url == "https://api.deepseek.com/v1"

        omitted = upsert_config(session, user.id, {"currency": "usd"})
        assert omitted.api_key_encrypted == first_encrypted
        assert omitted.currency == "USD"

        other = _create_user(session, "bob")
        invalid_cases = [
            (other.id, {"provider": "nope", "model": "x", "api_key": "k"}),
            (other.id, {"provider": "deepseek", "model": "", "api_key": "k"}),
            (other.id, {"provider": "deepseek", "model": "m"}),
            (
                other.id,
                {
                    "provider": "custom",
                    "model": "m",
                    "api_key": "k",
                    "base_url": "ftp://example.com",
                },
            ),
            (
                other.id,
                {
                    "provider": "custom",
                    "model": "m",
                    "api_key": "k",
                    "base_url": "https://user:pass@example.com/v1",
                },
            ),
            (
                other.id,
                {
                    "provider": "custom",
                    "model": "m",
                    "api_key": "k",
                    "base_url": "https://example.com/v1\nnext",
                },
            ),
            (
                other.id,
                {
                    "provider": "custom",
                    "model": "m",
                    "api_key": "k",
                    "base_url": "https://example.com/" + "a" * 520,
                },
            ),
            (
                other.id,
                {"provider": "custom", "model": "m", "api_key": "k", "base_url": ""},
            ),
            (
                user.id,
                {"provider": "deepseek", "model": "m", "input_price_per_million": -1},
            ),
            (user.id, {"provider": "deepseek", "model": "m", "monthly_budget": -0.1}),
            (user.id, {"provider": "deepseek", "model": "m", "currency": "TOOLONGCODE"}),
        ]
        for user_id, data in invalid_cases:
            with pytest.raises(ValueError):
                upsert_config(session, user_id, data)

        custom = upsert_config(
            session,
            other.id,
            {
                "provider": "custom",
                "model": "my-model",
                "api_key": "sk-custom-5678",
                "base_url": "https://llm.example.com/v1",
                "enabled": False,
            },
        )
        assert custom.base_url == "https://llm.example.com/v1"
        assert custom.currency == "CNY"
        assert custom.enabled is False
        assert get_config(session, other.id).id == custom.id

        assert delete_config(session, other.id) is True
        assert delete_config(session, other.id) is False
        assert get_config(session, other.id) is None
        assert config_payload(None)["configured"] is False

        start, end, label = month_bounds("2026-12")
        assert label == "2026-12"
        assert start == datetime(2026, 12, 1, tzinfo=timezone.utc)
        assert end == datetime(2027, 1, 1, tzinfo=timezone.utc)
        _, _, current_label = month_bounds(None)
        assert len(current_label) == 7
        with pytest.raises(ValueError):
            month_bounds("2026-13")
    finally:
        session.close()


def test_provider_or_base_url_change_requires_new_api_key(isolated_platform):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.agent.llm_config import upsert_config

    session = get_session_factory()()
    try:
        user = _create_user(session, "switch-key")
        first = upsert_config(
            session,
            user.id,
            {
                "provider": "openai",
                "model": "gpt-4o-mini",
                "api_key": "sk-old-openai-key",
            },
        )
        encrypted = first.api_key_encrypted
        with pytest.raises(ValueError, match="重新填写 API Key"):
            upsert_config(
                session,
                user.id,
                {"provider": "deepseek", "model": "deepseek-chat", "api_key": ""},
            )
        with pytest.raises(ValueError, match="重新填写 API Key"):
            upsert_config(
                session,
                user.id,
                {
                    "provider": "openai",
                    "base_url": "https://example.com/v1",
                    "model": "gpt-4o-mini",
                    "api_key": "",
                },
            )
        changed = upsert_config(
            session,
            user.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": "sk-new-deepseek-key",
            },
        )
        assert changed.provider == "deepseek"
        assert changed.api_key_encrypted != encrypted
    finally:
        session.close()


def test_base_url_rejects_ssrf_targets_unless_allowlisted(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.agent.llm_config import upsert_config

    session = get_session_factory()()
    try:
        user = _create_user(session, "ssrf-user")
        monkeypatch.delenv("HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS", raising=False)
        for base_url in (
            "http://127.0.0.1:11434/v1",
            "http://localhost:11434/v1",
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.8/v1",
            "https://example.com/v1?x=1",
            "https://example.com/v1#frag",
        ):
            with pytest.raises(ValueError):
                upsert_config(
                    session,
                    user.id,
                    {
                        "provider": "custom",
                        "model": "m",
                        "api_key": "sk-ssrf",
                        "base_url": base_url,
                    },
                )
        monkeypatch.setenv(
            "HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS", "127.0.0.1"
        )
        allowed = upsert_config(
            session,
            user.id,
            {
                "provider": "custom",
                "model": "local-model",
                "api_key": "sk-local",
                "base_url": "http://127.0.0.1:11434/v1",
            },
        )
        assert allowed.base_url == "http://127.0.0.1:11434/v1"
    finally:
        session.close()


def test_chat_completion_openai_pricing_and_ledger(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_config import upsert_config

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    session = get_session_factory()()
    try:
        user = _create_user(session, "openai-user")
        api_key = "sk-deepseek-secret-1234"
        upsert_config(
            session,
            user.id,
            {"provider": "deepseek", "model": "deepseek-chat", "api_key": api_key},
        )
        calls, holder = _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={
                    "id": "req-openai-1",
                    "choices": [{"message": {"role": "assistant", "content": "你好"}}],
                    "usage": {
                        "prompt_tokens": 1000,
                        "completion_tokens": 500,
                        "total_tokens": 1500,
                    },
                },
                headers={"x-request-id": "req-openai-1"},
            ),
        )
        result = llm_client.chat_completion(
            session,
            user.id,
            [{"role": "user", "content": "hello"}],
            operation="test:openai",
            temperature=0.3,
            max_tokens=256,
        )
        assert result["content"] == "你好"
        assert result["provider"] == "deepseek"
        assert result["model"] == "deepseek-chat"
        assert result["estimated"] is False
        usage = result["usage"]
        assert usage["prompt_tokens"] == 1000
        assert usage["completion_tokens"] == 500
        assert usage["total_tokens"] == 1500
        assert usage["input_cost"] == pytest.approx(0.002)
        assert usage["output_cost"] == pytest.approx(0.004)
        assert usage["total_cost"] == pytest.approx(0.006)
        assert usage["currency"] == "CNY"
        assert result["latency_ms"] >= 0
        assert isinstance(result["usage_event_id"], int)

        call = calls[0]
        assert call["url"] == "https://api.deepseek.com/v1/chat/completions"
        assert call["headers"]["Authorization"] == f"Bearer {api_key}"
        assert call["json"]["model"] == "deepseek-chat"
        assert call["json"]["messages"] == [{"role": "user", "content": "hello"}]
        assert call["json"]["temperature"] == 0.3
        assert call["json"]["max_tokens"] == 256
        assert holder["init_kwargs"]["follow_redirects"] is False

        events = session.scalars(select(AgentUsageEvent)).all()
        assert len(events) == 1
        event = events[0]
        assert event.id == result["usage_event_id"]
        assert event.user_id == user.id
        assert event.task_id is None
        assert event.operation == "test:openai"
        assert event.provider == "deepseek"
        assert event.model == "deepseek-chat"
        assert event.status == "ok"
        assert event.prompt_tokens == 1000
        assert event.completion_tokens == 500
        assert event.total_tokens == 1500
        assert event.input_cost == pytest.approx(0.002)
        assert event.output_cost == pytest.approx(0.004)
        assert event.total_cost == pytest.approx(0.006)
        assert event.currency == "CNY"
        assert event.price_input_per_million == pytest.approx(2.0)
        assert event.price_output_per_million == pytest.approx(8.0)
        assert event.request_id == "req-openai-1"
        meta = json.loads(event.meta_json)
        assert meta["pricing_known"] is True
        assert meta["usage_estimated"] is False
        assert api_key not in json.dumps(result, ensure_ascii=False)
        assert api_key not in (event.error or "")
        assert api_key not in event.meta_json

        # 配置价格 > 0 时优先使用配置价格，而不是预设参考价。
        upsert_config(
            session,
            user.id,
            {
                "input_price_per_million": 1.0,
                "output_price_per_million": 3.0,
                "api_key": "",
            },
        )
        _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={
                    "choices": [{"message": {"content": "ok"}}],
                    "usage": {
                        "prompt_tokens": 1_000_000,
                        "completion_tokens": 1_000_000,
                        "total_tokens": 2_000_000,
                    },
                }
            ),
        )
        second = llm_client.chat_completion(
            session, user.id, [{"role": "user", "content": "x"}], operation="test:custom-price"
        )
        assert second["usage"]["input_cost"] == pytest.approx(1.0)
        assert second["usage"]["output_cost"] == pytest.approx(3.0)
        assert second["usage"]["total_cost"] == pytest.approx(4.0)
        latest = session.scalars(
            select(AgentUsageEvent).order_by(AgentUsageEvent.id.desc())
        ).first()
        assert latest.price_input_per_million == pytest.approx(1.0)
        assert latest.price_output_per_million == pytest.approx(3.0)
    finally:
        session.close()


def test_chat_completion_anthropic_and_google_styles(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_config import upsert_config

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    session = get_session_factory()()
    try:
        user = _create_user(session, "multi-style")
        ant_key = "sk-ant-secret-9999"
        upsert_config(
            session,
            user.id,
            {
                "provider": "anthropic",
                "model": "claude-3-5-haiku-20241022",
                "api_key": ant_key,
            },
        )
        calls, _ = _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={
                    "id": "msg_1",
                    "content": [
                        {"type": "text", "text": "hi"},
                        {"type": "text", "text": " there"},
                    ],
                    "usage": {"input_tokens": 100, "output_tokens": 50},
                }
            ),
        )
        anthropic_result = llm_client.chat_completion(
            session,
            user.id,
            [
                {"role": "system", "content": "系统提示"},
                {"role": "user", "content": "你好"},
            ],
            operation="test:anthropic",
            max_tokens=128,
        )
        assert anthropic_result["content"] == "hi there"
        assert anthropic_result["usage"]["total_tokens"] == 150
        assert anthropic_result["usage"]["input_cost"] == pytest.approx(0.00008)
        assert anthropic_result["usage"]["output_cost"] == pytest.approx(0.0002)
        assert anthropic_result["usage"]["total_cost"] == pytest.approx(0.00028)
        call = calls[0]
        assert call["url"] == "https://api.anthropic.com/v1/messages"
        assert call["headers"]["x-api-key"] == ant_key
        assert call["headers"]["anthropic-version"] == "2023-06-01"
        assert call["json"]["system"] == "系统提示"
        assert call["json"]["messages"] == [{"role": "user", "content": "你好"}]
        assert call["json"]["max_tokens"] == 128

        # base_url 已包含 /v1/messages 时不重复追加。
        upsert_config(
            session,
            user.id,
            {"base_url": "https://proxy.example/v1/messages", "api_key": ant_key},
        )
        calls, _ = _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={
                    "content": [{"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }
            ),
        )
        llm_client.chat_completion(
            session, user.id, [{"role": "user", "content": "x"}], operation="test:anthropic-url"
        )
        assert calls[0]["url"] == "https://proxy.example/v1/messages"

        google_key = "sk-google-secret-4321"
        upsert_config(
            session,
            user.id,
            {
                "provider": "google",
                "model": "gemini-2.0-flash",
                "api_key": google_key,
                "base_url": "",
                "currency": "",
            },
        )
        calls, _ = _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={
                    "responseId": "resp-google-1",
                    "candidates": [
                        {
                            "content": {
                                "parts": [{"text": "A"}, {"text": "B"}]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 10,
                        "candidatesTokenCount": 5,
                        "totalTokenCount": 15,
                    },
                }
            ),
        )
        google_result = llm_client.chat_completion(
            session,
            user.id,
            [
                {"role": "system", "content": "系统"},
                {"role": "user", "content": "q1"},
                {"role": "assistant", "content": "a1"},
                {"role": "user", "content": "q2"},
            ],
            operation="test:google",
            max_tokens=64,
        )
        assert google_result["content"] == "AB"
        assert google_result["usage"]["total_tokens"] == 15
        assert google_result["usage"]["input_cost"] == pytest.approx(0.000001)
        assert google_result["usage"]["output_cost"] == pytest.approx(0.000002)
        assert google_result["usage"]["total_cost"] == pytest.approx(0.000003)
        assert google_result["usage"]["currency"] == "USD"
        call = calls[0]
        assert call["url"].startswith(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key="
        )
        assert google_key in call["url"]
        assert "Authorization" not in call["headers"]
        assert call["json"]["systemInstruction"] == {"parts": [{"text": "系统"}]}
        assert [item["role"] for item in call["json"]["contents"]] == [
            "user",
            "model",
            "user",
        ]
        assert call["json"]["generationConfig"]["maxOutputTokens"] == 64
        assert all(
            event.status == "ok" for event in session.scalars(select(AgentUsageEvent)).all()
        )
        all_events = session.scalars(select(AgentUsageEvent)).all()
        assert all(google_key not in event.error for event in all_events)
        assert all(google_key not in event.meta_json for event in all_events)
    finally:
        session.close()


def test_chat_completion_usage_estimation_and_unknown_pricing(
    isolated_platform, monkeypatch
):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_config import upsert_config

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    session = get_session_factory()()
    try:
        user = _create_user(session, "estimate-user")
        upsert_config(
            session,
            user.id,
            {
                "provider": "custom",
                "model": "mystery-model",
                "api_key": "sk-estimate-1234",
                "base_url": "https://llm.example/v1",
            },
        )
        _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={"choices": [{"message": {"content": "abcdefgh"}}]}
            ),
        )
        result = llm_client.chat_completion(
            session,
            user.id,
            [{"role": "user", "content": "12345678"}],
            operation="test:estimate",
        )
        assert result["estimated"] is True
        assert result["usage"]["prompt_tokens"] == 2
        assert result["usage"]["completion_tokens"] == 2
        assert result["usage"]["total_tokens"] == 4
        assert result["usage"]["input_cost"] == 0.0
        assert result["usage"]["output_cost"] == 0.0
        assert result["usage"]["total_cost"] == 0.0
        event = session.scalars(select(AgentUsageEvent)).first()
        meta = json.loads(event.meta_json)
        assert meta["usage_estimated"] is True
        assert meta["pricing_known"] is False
        assert event.price_input_per_million == 0.0
        assert event.price_output_per_million == 0.0
    finally:
        session.close()


def test_budget_exceeded_and_upstream_failure_ledger(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_config import upsert_config

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    session = get_session_factory()()
    try:
        user = _create_user(session, "budget-user")
        api_key = "sk-budget-secret-7777"
        upsert_config(
            session,
            user.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": api_key,
                "monthly_budget": 1.0,
            },
        )
        _add_event(
            session,
            user_id=user.id,
            created_at=datetime.now(timezone.utc),
            total_cost=1.0,
            prompt_tokens=10,
            completion_tokens=10,
            total_tokens=20,
            operation="test:seed",
        )
        calls, _ = _patch_httpx(
            monkeypatch,
            exc=AssertionError("预算不足时不应发起 HTTP 请求"),
        )
        with pytest.raises(llm_client.LLMBudgetExceeded) as excinfo:
            llm_client.chat_completion(
                session, user.id, [{"role": "user", "content": "hi"}], operation="test:budget"
            )
        message = str(excinfo.value)
        assert "已用" in message
        assert "预算" in message
        assert "CNY" in message
        assert calls == []
        assert len(session.scalars(select(AgentUsageEvent)).all()) == 1

        upsert_config(session, user.id, {"monthly_budget": 0.0, "api_key": ""})
        _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                status_code=500,
                text=f"upstream exploded key={api_key}",
                headers={"x-request-id": "fail-500"},
            ),
        )
        with pytest.raises(llm_client.LLMUpstreamError) as excinfo:
            llm_client.chat_completion(
                session, user.id, [{"role": "user", "content": "hi"}], operation="test:fail"
            )
        failure_text = str(excinfo.value)
        assert "HTTP 500" in failure_text
        assert api_key not in failure_text
        assert len(failure_text) <= 500
        events = session.scalars(
            select(AgentUsageEvent).order_by(AgentUsageEvent.id.desc())
        ).all()
        assert len(events) == 2
        failed = events[0]
        assert failed.status == "failed"
        assert failed.operation == "test:fail"
        assert failed.prompt_tokens == 0
        assert failed.completion_tokens == 0
        assert failed.total_tokens == 0
        assert failed.total_cost == 0.0
        assert failed.currency == "CNY"
        assert failed.request_id == "fail-500"
        assert api_key not in failed.error
        assert len(failed.error) <= 500
        assert failed.price_input_per_million == pytest.approx(2.0)

        # 底层网络异常也会转为 LLMUpstreamError 并记账，且不泄露密钥。
        _patch_httpx(monkeypatch, exc=RuntimeError(f"connect failed {api_key}"))
        with pytest.raises(llm_client.LLMUpstreamError) as excinfo:
            llm_client.chat_completion(
                session, user.id, [{"role": "user", "content": "hi"}], operation="test:net"
            )
        assert api_key not in str(excinfo.value)
        assert len(session.scalars(select(AgentUsageEvent)).all()) == 3
    finally:
        session.close()


def test_test_connection_uses_saved_config(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_config import upsert_config

    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    session = get_session_factory()()
    try:
        user = _create_user(session, "test-conn")
        upsert_config(
            session,
            user.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": "sk-test-connection-1234",
            },
        )
        calls, _ = _patch_httpx(
            monkeypatch,
            response=FakeResponse(
                payload={
                    "choices": [{"message": {"content": "OK"}}],
                    "usage": {
                        "prompt_tokens": 7,
                        "completion_tokens": 2,
                        "total_tokens": 9,
                    },
                }
            ),
        )
        result = llm_client.test_connection(session, user.id)
        assert result["ok"] is True
        assert result["reply"] == "OK"
        assert result["provider"] == "deepseek"
        assert result["model"] == "deepseek-chat"
        assert result["usage"]["total_tokens"] == 9
        assert result["latency_ms"] >= 0
        assert calls[0]["json"]["messages"] == [
            {"role": "user", "content": "Reply with OK."}
        ]
        assert calls[0]["json"]["max_tokens"] == 8
        event = session.scalars(select(AgentUsageEvent)).first()
        assert event.operation == "config:test"
        assert event.status == "ok"
    finally:
        session.close()


def test_usage_summary_and_billing_overview_service(isolated_platform):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.agent.llm_client import billing_overview, usage_summary
    from hsi_platform.services.agent.llm_config import upsert_config

    session = get_session_factory()()
    try:
        alice = _create_user(session, "alice", "researcher", "Alice")
        bob = _create_user(session, "bob", "viewer", "Bob")
        upsert_config(
            session,
            alice.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": "sk-usage-1234",
                "monthly_budget": 10.0,
            },
        )
        nov = datetime(2026, 11, 20, 8, 0, tzinfo=timezone.utc)
        dec3 = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
        dec5 = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
        dec10 = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
        _add_event(
            session,
            user_id=alice.id,
            created_at=nov,
            total_cost=5.0,
            prompt_tokens=1200,
            completion_tokens=800,
            total_tokens=2000,
            operation="workflow:paper",
        )
        ev_cny = _add_event(
            session,
            user_id=alice.id,
            created_at=dec5,
            total_cost=2.0,
            prompt_tokens=600,
            completion_tokens=400,
            total_tokens=1000,
            operation="workflow:paper",
        )
        ev_failed = _add_event(
            session,
            user_id=alice.id,
            created_at=dec10,
            total_cost=0.0,
            status="failed",
            operation="workflow:dataset",
        )
        ev_usd = _add_event(
            session,
            user_id=alice.id,
            created_at=dec3,
            total_cost=1.0,
            prompt_tokens=200,
            completion_tokens=100,
            total_tokens=300,
            currency="USD",
            operation="workflow:model",
        )

        summary = usage_summary(
            session, alice.id, month="2026-12", limit=1, offset=0
        )
        assert summary["month"] == "2026-12"
        assert summary["currency"] == "CNY"
        stats = summary["summary"]
        assert stats["month_requests"] == 3
        assert stats["month_prompt_tokens"] == 800
        assert stats["month_completion_tokens"] == 500
        assert stats["month_total_tokens"] == 1300
        assert stats["month_cost"] == pytest.approx(2.0)
        assert stats["month_cost_by_currency"]["CNY"] == pytest.approx(2.0)
        assert stats["month_cost_by_currency"]["USD"] == pytest.approx(1.0)
        assert stats["all_requests"] == 4
        assert stats["all_total_tokens"] == 3300
        assert stats["all_cost_by_currency"]["CNY"] == pytest.approx(7.0)
        assert stats["all_cost_by_currency"]["USD"] == pytest.approx(1.0)
        budget = summary["budget"]
        assert budget["monthly_budget"] == 10.0
        assert budget["currency"] == "CNY"
        assert budget["spent"] == pytest.approx(2.0)
        assert budget["remaining"] == pytest.approx(8.0)
        assert budget["used_percent"] == pytest.approx(20.0)
        assert budget["exceeded"] is False
        assert summary["total"] == 3
        assert len(summary["items"]) == 1
        item = summary["items"][0]
        assert item["id"] == ev_failed.id
        assert item["task_id"] is None
        assert item["status"] == "failed"
        assert item["operation"] == "workflow:dataset"
        assert item["created_at"]

        page = usage_summary(session, alice.id, month="2026-12", limit=2, offset=1)
        assert [row["id"] for row in page["items"]] == [ev_cny.id, ev_usd.id]
        page2 = usage_summary(session, alice.id, month="2026-12", limit=2, offset=2)
        assert len(page2["items"]) == 1
        assert page2["total"] == 3

        upsert_config(session, alice.id, {"monthly_budget": 2.0, "api_key": ""})
        exceeded = usage_summary(session, alice.id, month="2026-12")
        assert exceeded["budget"]["exceeded"] is True
        assert exceeded["budget"]["remaining"] == 0.0
        assert exceeded["budget"]["used_percent"] == pytest.approx(100.0)

        upsert_config(session, alice.id, {"monthly_budget": 0.0, "api_key": ""})
        unbounded = usage_summary(session, alice.id, month="2026-12")
        assert unbounded["budget"]["remaining"] is None
        assert unbounded["budget"]["used_percent"] is None
        assert unbounded["budget"]["exceeded"] is False

        empty_month = usage_summary(session, alice.id, month="2025-01")
        assert empty_month["summary"]["month_requests"] == 0
        assert empty_month["summary"]["all_requests"] == 4
        assert empty_month["total"] == 0

        billing = billing_overview(session, month="2026-12")
        assert billing["month"] == "2026-12"
        users_by_name = {row["username"]: row for row in billing["users"]}
        assert set(users_by_name) >= {"alice", "bob"}
        alice_row = users_by_name["alice"]
        assert alice_row["user_id"] == alice.id
        assert alice_row["configured"] is True
        assert alice_row["provider"] == "deepseek"
        assert alice_row["model"] == "deepseek-chat"
        assert alice_row["currency"] == "CNY"
        assert alice_row["monthly_budget"] == 0.0
        assert alice_row["requests"] == 3
        assert alice_row["prompt_tokens"] == 800
        assert alice_row["completion_tokens"] == 500
        assert alice_row["total_tokens"] == 1300
        assert alice_row["cost"] == pytest.approx(2.0)
        assert alice_row["cost_by_currency"]["USD"] == pytest.approx(1.0)
        assert alice_row["total_cost_all_time"] == pytest.approx(7.0)
        assert alice_row["total_cost_all_time_by_currency"]["CNY"] == pytest.approx(7.0)
        assert alice_row["total_cost_all_time_by_currency"]["USD"] == pytest.approx(1.0)
        assert alice_row["budget_used_percent"] is None
        assert alice_row["last_used_at"]
        bob_row = users_by_name["bob"]
        assert bob_row["configured"] is False
        assert bob_row["provider"] == ""
        assert bob_row["model"] == ""
        assert bob_row["requests"] == 0
        assert bob_row["total_cost_all_time"] == 0.0
        assert bob_row["budget_used_percent"] is None
        assert bob_row["last_used_at"] is None
        assert billing["totals"]["requests"] == 3
        assert billing["totals"]["prompt_tokens"] == 800
        assert billing["totals"]["completion_tokens"] == 500
        assert billing["totals"]["total_tokens"] == 1300
        assert billing["totals"]["cost_by_currency"]["CNY"] == pytest.approx(2.0)
        assert billing["totals"]["cost_by_currency"]["USD"] == pytest.approx(1.0)
    finally:
        session.close()


def test_auth_disabled_returns_400(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        config = client.get("/api/agent/llm/config")
        assert config.status_code == 400, config.text
        assert config.json()["detail"] == "请启用多用户认证账号以配置个人 API"
        usage = client.get("/api/agent/llm/usage")
        assert usage.status_code == 400
        billing = client.get("/api/agent/llm/billing")
        assert billing.status_code == 400
        workflow = client.post("/api/agent/workflows/paper/1")
        assert workflow.status_code == 400


def test_api_config_usage_billing_and_permissions(api_auth, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentTask, User
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_client import usage_summary

    client = api_auth
    _setup_admin(client)
    session = get_session_factory()()
    try:
        admin = session.scalar(select(User).where(User.username == "admin"))
        admin_id = admin.id
        _add_event(
            session,
            user_id=admin_id,
            created_at=datetime.now(timezone.utc),
            total_cost=0.5,
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
            operation="test:seed",
        )
    finally:
        session.close()

    created_viewer = client.post(
        "/api/users",
        json={
            "username": "viewer",
            "display_name": "Viewer",
            "password": "ViewerPass123!",
            "role": "viewer",
        },
    )
    assert created_viewer.status_code == 200, created_viewer.text

    empty = client.get("/api/agent/llm/config")
    assert empty.status_code == 200, empty.text
    assert empty.json()["configured"] is False

    bad = client.put(
        "/api/agent/llm/config",
        json={"provider": "nope", "model": "x", "api_key": "k"},
    )
    assert bad.status_code == 400
    assert "不支持" in bad.json()["detail"]

    api_key = "sk-admin-secret-1234"
    saved = client.put(
        "/api/agent/llm/config",
        json={
            "provider": "deepseek",
            "model": "deepseek-chat",
            "api_key": api_key,
            "monthly_budget": 5,
        },
    )
    assert saved.status_code == 200, saved.text
    saved_body = saved.json()
    assert saved_body["configured"] is True
    assert saved_body["api_key_masked"] == "****1234"
    assert saved_body["has_api_key"] is True
    assert api_key not in saved.text
    assert saved_body["providers"]

    fetched = client.get("/api/agent/llm/config")
    assert fetched.status_code == 200
    assert fetched.json()["provider"] == "deepseek"
    assert fetched.json()["api_key_masked"] == "****1234"

    usage = client.get("/api/agent/llm/usage?limit=1&offset=0")
    assert usage.status_code == 200, usage.text
    usage_body = usage.json()
    assert usage_body["total"] == 1
    assert usage_body["summary"]["month_requests"] == 1
    assert usage_body["budget"]["monthly_budget"] == 5.0
    assert usage_body["budget"]["spent"] == pytest.approx(0.5)

    # 测试连通性走已保存配置。
    _patch_httpx(
        monkeypatch,
        response=FakeResponse(
            payload={
                "choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
            }
        ),
    )
    tested = client.post("/api/agent/llm/config/test")
    assert tested.status_code == 200, tested.text
    tested_body = tested.json()
    assert tested_body["ok"] is True
    assert tested_body["reply"] == "OK"
    assert tested_body["usage"]["total_tokens"] == 5

    billing = client.get("/api/agent/llm/billing")
    assert billing.status_code == 200, billing.text
    billing_body = billing.json()
    names = {row["username"] for row in billing_body["users"]}
    assert {"admin", "viewer"} <= names
    assert billing_body["totals"]["requests"] == 2

    # viewer 不能使用智能体配置/工作流，也不能看 billing。
    assert client.post("/api/auth/logout").status_code == 200
    login_viewer = _login(client, "viewer", "ViewerPass123!")
    assert login_viewer.status_code == 200, login_viewer.text
    assert client.get("/api/agent/llm/config").status_code == 403
    assert client.get("/api/agent/llm/usage").status_code == 403
    assert client.post("/api/agent/workflows/paper/1").status_code == 403
    assert client.get("/api/agent/llm/billing").status_code == 403

    assert client.post("/api/auth/logout").status_code == 200
    assert _login(client).status_code == 200
    assert client.delete("/api/agent/llm/config").status_code == 200
    after_delete = client.get("/api/agent/llm/config")
    assert after_delete.status_code == 200
    assert after_delete.json()["configured"] is False


def _paper_json_content():
    return json.dumps(
        {
            "summary": "论文摘要",
            "suggested_tags": [
                "高光谱",
                "existing",
                "这是一个超过三十二个字符的特别特别特别特别特别特别特别长的标签名称",
                "",
                "分类",
                "论文阅读",
                "额外标签",
                "第六个标签",
                "第七个标签",
            ],
            "missing_fields": {
                "authors": "张三, 李四",
                "venue": "新期刊应被忽略",
                "year": 2024,
                "doi": "10.1109/TGRS.2024.1",
                "abstract": "这是补全的摘要",
            },
            "suggested_notes": "可关注方法",
            "confidence": 0.88,
            "warnings": [],
        },
        ensure_ascii=False,
    )


def test_workflow_paper_apply_and_ledger_integration(api_auth, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import (
        AgentTask,
        AgentUsageEvent,
        Paper,
        PaperContent,
        PaperTag,
        User,
    )

    client = api_auth
    _setup_admin(client)
    session = get_session_factory()()
    try:
        admin = session.scalar(select(User).where(User.username == "admin"))
        paper = Paper(
            title="测试论文",
            authors="",
            venue="已有期刊",
            year=None,
            doi="",
            abstract="",
            notes="原有笔记",
            status="reading",
            owner_id=admin.id,
        )
        session.add(paper)
        session.flush()
        session.add(PaperContent(paper_id=paper.id, content="论文正文内容" * 100))
        session.add(PaperTag(paper_id=paper.id, name="existing"))
        paper2 = Paper(title="第二篇", authors="", venue="", doi="", abstract="", notes="")
        session.add(paper2)
        session.commit()
        paper_id = paper.id
        paper2_id = paper2.id
        admin_id = admin.id
    finally:
        session.close()

    api_key = "sk-paper-secret-1234"
    response = client.put(
        "/api/agent/llm/config",
        json={
            "provider": "deepseek",
            "model": "deepseek-chat",
            "api_key": api_key,
        },
    )
    assert response.status_code == 200, response.text

    _patch_httpx(
        monkeypatch,
        response=FakeResponse(
            payload={
                "id": "req-paper",
                "choices": [{"message": {"content": _paper_json_content()}}],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 200,
                    "total_tokens": 300,
                },
            }
        ),
    )
    applied_resp = client.post(f"/api/agent/workflows/paper/{paper_id}")
    assert applied_resp.status_code == 200, applied_resp.text
    body = applied_resp.json()
    assert set(body) == {"task", "result", "applied", "usage"}
    assert body["task"]["kind"] == "llm_paper"
    assert body["task"]["status"] == "succeeded"
    assert body["task"]["target_type"] == "paper"
    assert body["task"]["target_id"] == paper_id
    assert body["task"]["attempts"] == 1
    assert body["task"]["finished_at"]
    assert body["task"]["result"]["provider"] == "deepseek"
    assert body["task"]["result"]["model"] == "deepseek-chat"
    assert body["task"]["result"]["usage"]["total_tokens"] == 300
    assert body["result"]["summary"] == "论文摘要"
    assert body["usage"]["total_tokens"] == 300
    assert body["applied"]["fields"] == ["authors", "year", "doi", "abstract"]
    assert body["applied"]["tags"] == [
        "高光谱",
        "分类",
        "论文阅读",
        "额外标签",
        "第六个标签",
    ]

    session = get_session_factory()()
    try:
        paper = session.get(Paper, paper_id)
        assert paper.authors == "张三, 李四"
        assert paper.venue == "已有期刊"
        assert paper.year == 2024
        assert paper.doi == "10.1109/TGRS.2024.1"
        assert paper.abstract == "这是补全的摘要"
        assert paper.title == "测试论文"
        assert paper.status == "reading"
        assert paper.notes == "原有笔记"
        tags = [row.name for row in paper.tags]
        assert "existing" in tags
        assert "高光谱" in tags
        assert "分类" in tags
        assert "第七个标签" not in tags
        assert all(len(name) <= 32 for name in tags)
        task = session.get(AgentTask, body["task"]["id"])
        assert task.kind == "llm_paper"
        assert task.created_by == admin_id
        assert task.attempts == 1
        result_json = json.loads(task.result_json)
        assert result_json["result"]["summary"] == "论文摘要"
        assert result_json["provider"] == "deepseek"
        assert "usage" in result_json
        event = session.scalars(
            select(AgentUsageEvent).where(AgentUsageEvent.task_id == task.id)
        ).first()
        assert event is not None
        assert event.status == "ok"
        assert event.operation == "workflow:paper"
        assert event.user_id == admin_id
        assert event.total_tokens == 300
        assert api_key not in event.error
        assert api_key not in event.meta_json
    finally:
        session.close()

    # apply=false 不修改论文。
    _patch_httpx(
        monkeypatch,
        response=FakeResponse(
            payload={
                "choices": [{"message": {"content": _paper_json_content()}}],
                "usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 80,
                    "total_tokens": 130,
                },
            }
        ),
    )
    no_apply = client.post(f"/api/agent/workflows/paper/{paper2_id}?apply=false")
    assert no_apply.status_code == 200, no_apply.text
    no_apply_body = no_apply.json()
    assert no_apply_body["applied"] == {"fields": [], "tags": []}
    assert no_apply_body["result"]["summary"] == "论文摘要"
    session = get_session_factory()()
    try:
        paper2 = session.get(Paper, paper2_id)
        assert paper2.authors == ""
        assert paper2.year is None
        assert paper2.tags == []
        task2 = session.get(AgentTask, no_apply_body["task"]["id"])
        assert task2.status == "succeeded"
        event2 = session.scalars(
            select(AgentUsageEvent).where(AgentUsageEvent.task_id == task2.id)
        ).first()
        assert event2 is not None
        assert event2.total_tokens == 130
    finally:
        session.close()


def test_workflows_dataset_model_run_and_parse_fallback(
    isolated_platform, monkeypatch
):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import (
        Dataset,
        DatasetClass,
        DatasetVersion,
        DatasetVersionWarning,
        ModelRegistry,
        Run,
        RunMetric,
        RunMetricClass,
        RunParam,
        RunResource,
        Split,
    )
    from hsi_platform.services.agent import workflows
    from hsi_platform.services.agent.llm_config import upsert_config

    session = get_session_factory()()
    try:
        user = _create_user(session, "workflow-user")
        upsert_config(
            session,
            user.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": "sk-workflow-1234",
            },
        )
        dataset = Dataset(slug="workflow-ds", name="测试数据集", description="描述")
        session.add(dataset)
        session.flush()
        version = DatasetVersion(
            dataset_id=dataset.id,
            version=1,
            height=12,
            width=14,
            bands=20,
            dtype="float32",
            status="ready",
        )
        session.add(version)
        session.flush()
        session.add_all(
            [
                DatasetClass(version_id=version.id, class_id=1, name="植被", pixel_count=100),
                DatasetClass(version_id=version.id, class_id=2, name="水体", pixel_count=60),
            ]
        )
        session.add(DatasetVersionWarning(version_id=version.id, message="类别不均衡"))
        split = Split(
            dataset_version_id=version.id,
            name="默认划分",
            method="ratio",
            seed=42,
            train_count=2,
            val_count=1,
            test_count=1,
            fingerprint="fp-1",
        )
        session.add(split)
        model = ModelRegistry(
            slug="workflow-model",
            name="测试模型",
            family="Test",
            description="模型描述",
            status="ready",
        )
        session.add(model)
        session.flush()
        run = Run(
            name="基线实验",
            model_id=model.id,
            dataset_version_id=version.id,
            status="completed",
            device="cuda:0",
            duration_sec=12.5,
            best_epoch=3,
            seed=42,
            owner_id=user.id,
        )
        session.add(run)
        session.flush()
        session.add_all(
            [
                RunParam(
                    run_id=run.id,
                    section="model",
                    key="patch_size",
                    value_text="13",
                    value_type="int",
                ),
                RunParam(
                    run_id=run.id,
                    section="training",
                    key="epochs",
                    value_text="100",
                    value_type="int",
                ),
                RunResource(
                    run_id=run.id,
                    gpu_index=0,
                    gpu_memory_peak_mb=1024,
                    samples=5,
                    scope="process",
                ),
            ]
        )
        metric = RunMetric(
            run_id=run.id,
            epoch=3,
            phase="test",
            oa=0.9,
            aa=0.88,
            kappa=0.85,
        )
        session.add(metric)
        session.flush()
        session.add(
            RunMetricClass(
                metric_id=metric.id,
                class_id=1,
                accuracy=0.92,
                f1=0.91,
                support=10,
            )
        )
        session.commit()
        dataset_id = dataset.id
        model_id = model.id
        run_id = run.id
        user_id = user.id
    finally:
        session.close()

    responses = [
        json.dumps(
            {
                "summary": "数据集诊断",
                "diagnosis": "质量尚可",
                "risks": ["类别不均衡"],
                "suggested_steps": ["补充少数类样本"],
                "recommended_protocol": "5x2 CV",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "summary": "模型就绪",
                "readiness": "ready",
                "issues": [],
                "adapter_improvements": ["补全日志解析"],
                "test_plan": ["在测试数据集上跑 1 个 epoch"],
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "summary": "实验结果良好",
                "strengths": ["OA 达到 0.9"],
                "concerns": ["仅单次运行"],
                "next_experiments": ["增加随机种子"],
                "parameter_suggestions": ["增大 patch_size"],
            },
            ensure_ascii=False,
        ),
        "plain text without json",
    ]
    recorded = []

    def fake_chat_completion(session_, user_id_, messages, **kwargs):
        recorded.append({"user_id": user_id_, "messages": messages, **kwargs})
        content = responses.pop(0)
        return {
            "content": content,
            "provider": "deepseek",
            "model": "deepseek-chat",
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 20,
                "total_tokens": 30,
                "input_cost": 0.0,
                "output_cost": 0.0,
                "total_cost": 0.0,
                "currency": "CNY",
            },
            "usage_event_id": 1,
            "latency_ms": 7,
            "estimated": False,
        }

    monkeypatch.setattr(workflows, "chat_completion", fake_chat_completion)

    session = get_session_factory()()
    try:
        dataset_out = workflows.dataset_workflow(session, user_id, dataset_id)
        assert dataset_out["task"].kind == "llm_dataset"
        assert dataset_out["task"].status == "succeeded"
        assert dataset_out["task"].target_type == "dataset"
        assert dataset_out["task"].target_id == dataset_id
        assert dataset_out["task"].attempts == 1
        assert dataset_out["result"]["diagnosis"] == "质量尚可"
        assert dataset_out["applied"] == {}
        assert dataset_out["usage"]["total_tokens"] == 30
        dataset_prompt = recorded[0]["messages"][1]["content"]
        assert "测试数据集" in dataset_prompt
        assert "类别不均衡" in dataset_prompt
        assert "fp-1" in dataset_prompt

        model_out = workflows.model_workflow(session, user_id, model_id)
        assert model_out["task"].kind == "llm_model"
        assert model_out["task"].status == "succeeded"
        assert model_out["task"].target_id == model_id
        assert model_out["result"]["readiness"] == "ready"
        model_prompt = recorded[1]["messages"][1]["content"]
        assert "测试模型" in model_prompt
        assert "基线实验" in model_prompt
        assert "0.9" in model_prompt
        assert "capabilities" in model_prompt

        run_out = workflows.run_workflow(session, user_id, run_id)
        assert run_out["task"].kind == "llm_run"
        assert run_out["task"].status == "succeeded"
        assert run_out["task"].target_id == run_id
        assert run_out["result"]["strengths"] == ["OA 达到 0.9"]
        run_prompt = recorded[2]["messages"][1]["content"]
        assert "基线实验" in run_prompt
        assert "cuda:0" in run_prompt
        assert "12.5" in run_prompt
        assert "gpu_memory_peak_mb" in run_prompt
        assert "per_class" in run_prompt

        for call in recorded[:3]:
            assert call["temperature"] == 0.2
            assert 1500 <= call["max_tokens"] <= 2048
            assert call["task_id"] is not None
            assert "JSON" in call["messages"][0]["content"]

        fallback = workflows.dataset_workflow(session, user_id, dataset_id)
        assert fallback["result"]["parse_error"] is True
        assert fallback["result"]["summary"] == "plain text without json"
        assert fallback["task"].status == "succeeded"
    finally:
        session.close()

    parsed = workflows._parse_json_object('prefix ```json\n{"a": {"b": 1}, "t": "x}y"}\n```')
    assert parsed == {"a": {"b": 1}, "t": "x}y"}
    bad = workflows._parse_json_object("not json at all")
    assert bad == {"summary": "not json at all", "parse_error": True}


def test_workflow_failures_and_http_mapping(api_auth, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentTask, AgentUsageEvent, Paper, User
    from hsi_platform.services.agent import llm_client

    client = api_auth
    _setup_admin(client)
    session = get_session_factory()()
    try:
        admin = session.scalar(select(User).where(User.username == "admin"))
        paper = Paper(title="失败测试论文", owner_id=admin.id)
        session.add(paper)
        session.commit()
        paper_id = paper.id
        admin_id = admin.id
    finally:
        session.close()

    not_found = client.post("/api/agent/workflows/paper/999999")
    assert not_found.status_code == 404
    assert not_found.json()["detail"] == "论文不存在"

    # 未配置个人 API：创建失败任务并返回 400。
    missing_config = client.post(f"/api/agent/workflows/paper/{paper_id}")
    assert missing_config.status_code == 400, missing_config.text
    assert "尚未配置" in missing_config.json()["detail"]
    session = get_session_factory()()
    try:
        tasks = session.scalars(select(AgentTask)).all()
        assert len(tasks) == 1
        assert tasks[0].status == "failed"
        assert tasks[0].kind == "llm_paper"
        assert "尚未配置" in tasks[0].error
        assert tasks[0].finished_at is not None
    finally:
        session.close()

    saved = client.put(
        "/api/agent/llm/config",
        json={
            "provider": "deepseek",
            "model": "deepseek-chat",
            "api_key": "sk-fail-secret-1234",
            "monthly_budget": 1.0,
        },
    )
    assert saved.status_code == 200, saved.text
    session = get_session_factory()()
    try:
        _add_event(
            session,
            user_id=admin_id,
            created_at=datetime.now(timezone.utc),
            total_cost=1.0,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            operation="test:seed",
        )
    finally:
        session.close()
    budget_blocked = client.post(f"/api/agent/workflows/paper/{paper_id}")
    assert budget_blocked.status_code == 402, budget_blocked.text
    assert "预算" in budget_blocked.json()["detail"]
    session = get_session_factory()()
    try:
        failed_tasks = session.scalars(
            select(AgentTask).order_by(AgentTask.id.desc())
        ).all()
        assert failed_tasks[0].status == "failed"
        assert "预算" in failed_tasks[0].error
        assert len(session.scalars(select(AgentUsageEvent)).all()) == 1
    finally:
        session.close()

    assert client.put(
        "/api/agent/llm/config",
        json={"monthly_budget": 0, "api_key": ""},
    ).status_code == 200
    _patch_httpx(
        monkeypatch,
        response=FakeResponse(
            status_code=503,
            text="service unavailable sk-fail-secret-1234",
        ),
    )
    upstream = client.post(f"/api/agent/workflows/paper/{paper_id}")
    assert upstream.status_code == 502, upstream.text
    assert "sk-fail-secret-1234" not in upstream.text
    session = get_session_factory()()
    try:
        latest_task = session.scalars(
            select(AgentTask).order_by(AgentTask.id.desc())
        ).first()
        assert latest_task.status == "failed"
        assert "HTTP 503" in latest_task.error
        assert "sk-fail-secret-1234" not in latest_task.error
        ledger = session.scalars(
            select(AgentUsageEvent)
            .where(AgentUsageEvent.task_id == latest_task.id)
            .order_by(AgentUsageEvent.id.desc())
        ).all()
        assert len(ledger) == 1
        assert ledger[0].status == "failed"
        assert "sk-fail-secret-1234" not in ledger[0].error
    finally:
        session.close()
