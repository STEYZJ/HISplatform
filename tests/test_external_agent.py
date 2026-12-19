from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

PASSWORD = "StrongPass123!"
VIEWER_PASSWORD = "ViewerPass123!"


@pytest.fixture(autouse=True)
def _test_env(monkeypatch):
    from hsi_platform.services.agent import llm_client

    monkeypatch.setenv(
        "HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS", "llm.example.com"
    )
    llm_client._budget_reserved.clear()
    yield
    llm_client._budget_reserved.clear()


@pytest.fixture()
def auth_app(isolated_platform, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services.auth import reset_login_limiter

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    reset_login_limiter()
    reset_settings_cache()
    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        yield app, client
    reset_login_limiter()
    reset_settings_cache()


def _setup_admin(client: TestClient) -> None:
    response = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


def _login(client: TestClient, username: str = "admin", password: str = PASSWORD):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return response


def _new_token(client: TestClient, scopes=None, name="token") -> tuple[str, dict]:
    body: dict = {"name": name}
    if scopes is not None:
        body["scopes"] = scopes
    response = client.post("/api/auth/tokens", json=body)
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["token"], payload["item"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _mcp_call(
    client: TestClient,
    token: str,
    name: str,
    arguments: dict | None = None,
    *,
    request_id: int = 1,
) -> dict:
    response = client.post(
        "/api/mcp",
        headers=_bearer(token),
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "result" in payload, payload
    return payload["result"]


def _tool_data(result: dict) -> object:
    assert not result.get("isError"), result
    if "structuredContent" in result:
        return result["structuredContent"]
    return json.loads(result["content"][0]["text"])


def _configure_llm(
    client: TestClient,
    *,
    provider: str = "deepseek",
    model: str = "deepseek-chat",
    api_key: str = "sk-upstream-secret",
    base_url: str | None = "https://llm.example.com/v1",
    monthly_budget: float = 0,
    input_price: float = 1.0,
    output_price: float = 2.0,
):
    payload = {
        "provider": provider,
        "model": model,
        "api_key": api_key,
        "monthly_budget": monthly_budget,
        "input_price_per_million": input_price,
        "output_price_per_million": output_price,
        "currency": "CNY",
    }
    if base_url is not None:
        payload["base_url"] = base_url
    response = client.put("/api/agent/llm/config", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


class FakeResponse:
    def __init__(
        self,
        *,
        status_code=200,
        payload=None,
        text=None,
        headers=None,
        lines=None,
    ):
        self.status_code = status_code
        self._payload = payload
        self._text = text
        self.headers = headers or {}
        self._lines = list(lines or [])
        self.closed = False

    @property
    def text(self):
        if self._text is not None:
            return self._text
        return json.dumps(
            self._payload if self._payload is not None else {}, ensure_ascii=False
        )

    @property
    def content(self):
        return self.text.encode("utf-8")

    def json(self):
        if self._payload is None:
            raise ValueError("no json payload")
        return self._payload

    def read(self):
        return self.content

    def iter_lines(self):
        for line in self._lines:
            yield line

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, *, response=None, exc=None, calls=None):
        self.response = response
        self.exc = exc
        self.calls = calls if calls is not None else []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self):
        self.closed = True
        response = getattr(self, "response", None)
        if response is not None and hasattr(response, "close"):
            response.close()

    def post(self, url, headers=None, json=None):
        self.calls.append({"method": "POST", "url": url, "headers": headers, "json": json})
        if self.exc is not None:
            raise self.exc
        return self.response

    def build_request(self, method, url, headers=None, json=None):
        request = {"method": method, "url": url, "headers": headers, "json": json}
        self.calls.append(request)
        return request

    def send(self, request, stream=False):
        if self.exc is not None:
            raise self.exc
        return self.response


def _patch_gateway_client(
    monkeypatch, *, response=None, exc=None
) -> tuple[list[dict], dict]:
    from hsi_platform.services.agent import llm_gateway

    calls: list[dict] = []
    holder: dict = {}

    class Client(FakeClient):
        def __init__(self, *args, **kwargs):
            holder["init_kwargs"] = kwargs
            super().__init__(response=response, exc=exc, calls=calls)

    monkeypatch.setattr(llm_gateway.httpx, "Client", Client)
    return calls, holder


def test_token_scopes_validation_and_enforcement(auth_app):
    _app, client = auth_app
    _setup_admin(client)

    default_plain, default_item = _new_token(client)
    assert default_item["scopes"] == "read,write"

    invalid = client.post("/api/auth/tokens", json={"scopes": ["root"]})
    assert invalid.status_code == 400
    assert "无效的 API Token 权限" in invalid.json()["detail"]
    empty = client.post("/api/auth/tokens", json={"scopes": []})
    assert empty.status_code == 400

    agent_plain, agent_item = _new_token(
        client, ["write", "agent", "read"], name="agent"
    )
    assert agent_item["scopes"] == "read,write,agent"

    read_plain, _read_item = _new_token(client, ["read"], name="read-only")

    client.cookies.clear()
    # read-only token can read but cannot write or use the agent-only endpoints.
    assert client.get("/api/models", headers=_bearer(read_plain)).status_code == 200
    blocked = client.post(
        "/api/runs",
        headers=_bearer(read_plain),
        json={"dataset_version_id": 1, "model_id": 1},
    )
    assert blocked.status_code == 403
    assert "write" in blocked.json()["detail"]
    mcp_blocked = client.post(
        "/api/mcp", headers=_bearer(read_plain), json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
    )
    assert mcp_blocked.status_code == 403
    assert "agent" in mcp_blocked.json()["detail"]

    # no-agent legacy token still works for normal API but not agent endpoints.
    assert client.get("/api/models", headers=_bearer(default_plain)).status_code == 200
    no_agent = client.get("/api/agent/external/config", headers=_bearer(default_plain))
    assert no_agent.status_code == 403
    assert "agent" in no_agent.json()["detail"]

    ok = client.post(
        "/api/mcp",
        headers=_bearer(agent_plain),
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert ok.status_code == 200, ok.text


def test_gateway_models_config_and_non_stream_ledger(auth_app, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent, User
    from hsi_platform.services.agent import llm_client, llm_gateway

    _app, client = auth_app
    _setup_admin(client)
    token, _ = _new_token(client, ["read", "write", "agent"])
    client.cookies.clear()

    assert client.get(
        "/api/agent/gateway/v1/models", headers=_bearer(token)
    ).status_code == 400

    # Configure via the logged-in cookie session first.
    _login(client)
    config = _configure_llm(client)
    assert config["configured"] is True
    client.cookies.clear()

    info = client.get("/api/agent/external/config", headers=_bearer(token))
    assert info.status_code == 200, info.text
    info_body = info.json()
    assert info_body["gateway"]["supported"] is True
    assert info_body["gateway"]["base_url_path"] == "/api/agent/gateway/v1"
    assert info_body["mcp"]["endpoint_path"] == "/api/mcp"
    assert info_body["required_token_scopes"] == ["read", "write", "agent"]
    assert "sk-upstream-secret" not in info.text

    models = client.get("/api/agent/gateway/v1/models", headers=_bearer(token))
    assert models.status_code == 200
    assert models.json()["data"][0]["id"] == "deepseek-chat"

    upstream = FakeResponse(
        payload={
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": "deepseek-chat",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "hello"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "total_tokens": 150,
            },
        },
        headers={"x-request-id": "upstream-req-1"},
    )
    calls, holder = _patch_gateway_client(monkeypatch, response=upstream)
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "be helpful"},
            {"role": "user", "content": "hi"},
        ],
        "tools": [{"type": "function", "function": {"name": "demo"}}],
        "max_tokens": 64,
    }
    response = client.post(
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json=payload,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["choices"][0]["message"]["content"] == "hello"
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == "https://llm.example.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-upstream-secret"
    assert call["json"]["model"] == "deepseek-chat"
    assert call["json"]["messages"] == payload["messages"]
    assert call["json"]["tools"] == payload["tools"]
    assert call["json"]["max_tokens"] == 64
    assert token not in json.dumps(call)
    assert upstream.closed is True

    session = get_session_factory()()
    try:
        user = session.scalar(select(User).where(User.username == "admin"))
        events = session.scalars(
            select(AgentUsageEvent).order_by(AgentUsageEvent.id.desc())
        ).all()
        assert len(events) == 1
        event = events[0]
        assert event.user_id == user.id
        assert event.provider == "deepseek"
        assert event.model == "deepseek-chat"
        assert event.operation == "gateway.chat"
        assert (event.prompt_tokens, event.completion_tokens, event.total_tokens) == (
            100,
            50,
            150,
        )
        assert event.total_cost == pytest.approx((100 * 1 + 50 * 2) / 1_000_000)
        assert event.currency == "CNY"
        assert event.status == "ok"
        meta = json.loads(event.meta_json)
        assert meta["requested_model"] == "gpt-4o-mini"
        assert meta["usage_estimated"] is False
        assert llm_client._reserved_budget(user.id, "CNY") == 0.0
    finally:
        session.close()

    # Upstream failure records a failed event and does not leak the API key.
    failed = FakeResponse(status_code=500, text="bad sk-upstream-secret")
    _patch_gateway_client(monkeypatch, response=failed)
    response = client.post(
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 502
    assert response.json()["error"]["type"] == "upstream_error"
    assert "sk-upstream-secret" not in response.text
    session = get_session_factory()()
    try:
        events = session.scalars(
            select(AgentUsageEvent).order_by(AgentUsageEvent.id.desc())
        ).all()
        assert len(events) == 2
        assert events[0].status == "failed"
        assert events[0].prompt_tokens == 0
        assert "sk-upstream-secret" not in events[0].error
        assert llm_client._reserved_budget(events[0].user_id or 0, "CNY") == 0.0
    finally:
        session.close()

    # Missing messages is rejected before upstream.
    invalid = client.post(
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json={"model": "x"},
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["type"] == "invalid_request_error"


def test_gateway_budget_and_non_openai_provider(auth_app, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent, User
    from hsi_platform.services.agent import llm_client

    _app, client = auth_app
    _setup_admin(client)
    _login(client)
    token, _ = _new_token(client, ["read", "write", "agent"])
    _configure_llm(client, monthly_budget=0.000001)
    client.cookies.clear()

    calls, _ = _patch_gateway_client(monkeypatch)
    exceeded = client.post(
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json={"messages": [{"role": "user", "content": "x" * 100}]},
    )
    assert exceeded.status_code == 402
    assert exceeded.json()["error"]["type"] == "insufficient_quota"
    assert calls == []
    session = get_session_factory()()
    try:
        user = session.scalar(select(User).where(User.username == "admin"))
        assert llm_client._reserved_budget(user.id, "CNY") == 0.0
        assert session.scalar(select(AgentUsageEvent)) is None
    finally:
        session.close()

    # Switch to a non-OpenAI-compatible provider: gateway refuses with a clear message.
    _login(client)
    _configure_llm(
        client,
        provider="anthropic",
        model="claude-3-5-sonnet",
        base_url="https://llm.example.com/anthropic",
        api_key="sk-anthropic-secret",
        monthly_budget=0,
    )
    info = client.get("/api/agent/external/config")
    assert info.status_code == 200
    assert info.json()["gateway"]["supported"] is False
    assert "OpenAI 兼容" in info.json()["gateway"]["reason"]
    client.cookies.clear()
    response = client.post(
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 400
    assert "OpenAI 兼容" in response.json()["error"]["message"]


def test_gateway_streaming_route_records_usage(auth_app, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentUsageEvent

    _app, client = auth_app
    _setup_admin(client)
    _login(client)
    token, _ = _new_token(client, ["read", "write", "agent"])
    _configure_llm(client, monthly_budget=10)
    client.cookies.clear()

    lines = [
        'data: {"choices":[{"delta":{"role":"assistant","content":"hel"}}]}',
        "",
        'data: {"choices":[{"delta":{"content":"lo"}}]}',
        "",
        'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":4,"total_tokens":24}}',
        "",
        "data: [DONE]",
        "",
    ]
    response_obj = FakeResponse(
        lines=lines, headers={"x-request-id": "stream-req-1"}
    )
    calls, _ = _patch_gateway_client(monkeypatch, response=response_obj)
    with client.stream(
        "POST",
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json={"messages": [{"role": "user", "content": "hi"}], "stream": True},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    assert "hel" in text and "[DONE]" in text
    assert calls[0]["json"]["stream"] is True
    assert response_obj.closed is True

    session = get_session_factory()()
    try:
        event = session.scalar(select(AgentUsageEvent).order_by(AgentUsageEvent.id.desc()))
        assert event is not None
        assert event.operation == "gateway.chat.stream"
        assert (event.prompt_tokens, event.completion_tokens, event.total_tokens) == (20, 4, 24)
        assert event.status == "ok"
        assert event.request_id == "stream-req-1"
        assert llm_client_budget_empty(event.user_id)
    finally:
        session.close()

    # Stream upstream HTTP error is returned before streaming starts.
    error_response = FakeResponse(status_code=503, text="down")
    _patch_gateway_client(monkeypatch, response=error_response)
    failed = client.post(
        "/api/agent/gateway/v1/chat/completions",
        headers=_bearer(token),
        json={"messages": [{"role": "user", "content": "hi"}], "stream": True},
    )
    assert failed.status_code == 502
    assert failed.json()["error"]["type"] == "upstream_error"
    assert error_response.closed is True


def llm_client_budget_empty(user_id):
    from hsi_platform.services.agent import llm_client

    return llm_client._reserved_budget(user_id, "CNY") == 0.0


def test_mcp_protocol_tool_dispatch_and_role_limits(auth_app):
    _app, client = auth_app
    _setup_admin(client)
    agent_token, _ = _new_token(client, ["read", "write", "agent"])
    read_only_token, _ = _new_token(client, ["read", "agent"])
    no_read_token, _ = _new_token(client, ["write", "agent"])
    client.cookies.clear()

    def rpc(payload, token=agent_token):
        return client.post("/api/mcp", headers=_bearer(token), json=payload)

    init = rpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
        }
    )
    assert init.status_code == 200, init.text
    result = init.json()["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"]["tools"]["listChanged"] is False
    assert result["serverInfo"]["name"] == "HISplatform"

    notification = rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notification.status_code == 202
    assert notification.content == b""

    ping = rpc({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping.status_code == 200
    assert ping.json()["result"] == {}

    tools = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    names = {item["name"] for item in tools.json()["result"]["tools"]}
    assert {
        "platform_overview",
        "list_datasets",
        "list_models",
        "list_runs",
        "get_run",
        "create_run",
        "create_sweep",
        "cancel_run",
        "get_benchmarks",
        "list_papers",
        "update_paper",
    } <= names
    assert len(names) >= 100
    for extra in (
        "upload_dataset",
        "update_dataset",
        "upload_paper",
        "import_model_package",
        "download_run_bundle",
        "get_pixel_spectrum",
        "get_split_map",
        "list_users",
        "update_settings",
        "platform_api_request",
        "describe_platform_api_operation",
        "list_platform_api_endpoints",
    ):
        assert extra in names

    listed = rpc(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "list_models", "arguments": {}},
        }
    )
    assert listed.status_code == 200
    tool_result = listed.json()["result"]
    assert not tool_result.get("isError")
    parsed = json.loads(tool_result["content"][0]["text"])
    assert isinstance(parsed, list)
    assert tool_result["structuredContent"] == {"items": parsed}

    overview = rpc(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "platform_overview", "arguments": {}},
        }
    )
    assert not overview.json()["result"].get("isError")

    missing = rpc(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "get_run", "arguments": {"run_id": 999999}},
        }
    )
    error_result = missing.json()["result"]
    assert error_result["isError"] is True
    assert "HTTP 404" in error_result["content"][0]["text"]

    unknown = rpc(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        }
    )
    assert unknown.json()["error"]["code"] == -32602

    bad_args = rpc(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "get_run", "arguments": {"run_id": "abc"}},
        }
    )
    assert bad_args.json()["result"]["isError"] is True
    assert "run_id" in bad_args.json()["result"]["content"][0]["text"]

    bad_method = rpc({"jsonrpc": "2.0", "id": 9, "method": "unknown/method"})
    assert bad_method.json()["error"]["code"] == -32601

    # read+agent token (without write) can call read tools, but write tools fail in internal API.
    read_list = rpc(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "list_models", "arguments": {}},
        },
        token=read_only_token,
    )
    assert not read_list.json()["result"].get("isError")
    read_write = rpc(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "create_run",
                "arguments": {"dataset_version_id": 1, "model_id": 1},
            },
        },
        token=read_only_token,
    )
    assert read_write.json()["result"]["isError"] is True
    assert "write" in read_write.json()["result"]["content"][0]["text"]

    # agent+write token without read fails read tools.
    no_read = rpc(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {"name": "list_models", "arguments": {}},
        },
        token=no_read_token,
    )
    assert no_read.json()["result"]["isError"] is True
    assert "read" in no_read.json()["result"]["content"][0]["text"]

    # Viewer token can read via MCP but is blocked on write tools by role rules.
    login = _login(client)
    assert login.status_code == 200
    created = client.post(
        "/api/users",
        json={
            "username": "viewer1",
            "display_name": "Viewer",
            "password": VIEWER_PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text
    client.cookies.clear()
    _login(client, "viewer1", VIEWER_PASSWORD)
    viewer_token, _ = _new_token(client, ["read", "write", "agent"], name="viewer-agent")
    client.cookies.clear()
    viewer_read = rpc(
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {"name": "list_models", "arguments": {}},
        },
        token=viewer_token,
    )
    assert not viewer_read.json()["result"].get("isError")
    viewer_write = rpc(
        {
            "jsonrpc": "2.0",
            "id": 14,
            "method": "tools/call",
            "params": {
                "name": "update_paper",
                "arguments": {"paper_id": 1, "title": "new"},
            },
        },
        token=viewer_token,
    )
    assert viewer_write.json()["result"]["isError"] is True
    assert "只读用户" in viewer_write.json()["result"]["content"][0]["text"]

    # MCP outer authentication requirements.
    assert client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    bad_json = client.post(
        "/api/mcp",
        headers={**_bearer(agent_token), "Content-Type": "application/json"},
        content=b"not-json",
    )
    assert bad_json.status_code == 400
    assert bad_json.json()["error"]["code"] == -32700




def test_mcp_catalog_covers_all_platform_operations(auth_app):
    from hsi_platform.api import mcp as mcp_module

    app, client = auth_app
    _setup_admin(client)
    token, _ = _new_token(client, ["read", "write", "agent"])
    client.cookies.clear()

    # Every semantic tool maps to a real OpenAPI operation and derives a schema.
    catalog = mcp_module._build_catalog(app)
    assert len(catalog) == len(mcp_module.TOOL_SPECS) + 3
    upload_schema = catalog["upload_dataset"].input_schema
    assert "files" in upload_schema["properties"]
    file_item = upload_schema["properties"]["files"]["items"]
    assert set(file_item["required"]) == {"filename", "content_base64"}
    assert "content_base64" in file_item["properties"]
    update_llm_schema = catalog["update_llm_config"].input_schema
    assert "api_key" in update_llm_schema["properties"]
    assert "model" in update_llm_schema["required"]
    assert "content" in catalog["send_chat_message"].input_schema["properties"]

    # Discovery lists all REST operations and whether they are callable via MCP/generic.
    listed = _mcp_call(
        client,
        token,
        "list_platform_api_endpoints",
        {"limit": 500},
        request_id=101,
    )
    listing = _tool_data(listed)
    assert listing["total"] >= 130
    by_key = {(item["method"], item["path"]): item for item in listing["items"]}
    assert by_key[("GET", "/api/datasets")]["tool"] == "list_datasets"
    assert by_key[("GET", "/api/datasets")]["via"] == "mcp_tool"
    assert by_key[("POST", "/api/datasets/upload")]["tool"] == "upload_dataset"
    assert by_key[("POST", "/api/auth/mfa/setup")]["via"] == "platform_api_request"
    assert by_key[("POST", "/api/mcp")]["excluded_reason"]
    assert by_key[("GET", "/api/runs/{run_id}/events")]["excluded_reason"]
    assert by_key[("GET", "/api/files/{file_id}")]["excluded_reason"]
    assert by_key[("GET", "/api/runs/{run_id}/bundle")]["excluded_reason"]
    assert by_key[("POST", "/api/agent/gateway/v1/chat/completions")]["excluded_reason"]
    for item in listing["items"]:
        assert item["tool"] or item["via"] or item["excluded_reason"], item

    filtered = _tool_data(
        _mcp_call(
            client,
            token,
            "list_platform_api_endpoints",
            {"q": "upload_paper", "limit": 20},
            request_id=102,
        )
    )
    assert any(item["tool"] == "upload_paper" for item in filtered["items"])

    described = _tool_data(
        _mcp_call(
            client,
            token,
            "describe_platform_api_operation",
            {"method": "GET", "path": "/api/datasets/{dataset_id}"},
            request_id=103,
        )
    )
    assert described["mcp_tool"] == "get_dataset"
    assert described["via"] == "mcp_tool"
    assert any(p["name"] == "dataset_id" for p in described["parameters"])

    upload_desc = _tool_data(
        _mcp_call(
            client,
            token,
            "describe_platform_api_operation",
            {"method": "POST", "path": "/api/datasets/upload"},
            request_id=104,
        )
    )
    mul_schema = upload_desc["request_body"]["multipart/form-data"]
    assert "content_base64" in mul_schema["properties"]["files"]["items"]["properties"]

    # Unknown / invalid describe calls are tool errors.
    bad_desc = _mcp_call(
        client,
        token,
        "describe_platform_api_operation",
        {"method": "GET", "path": "/api/datasets/{dataset_id}"},
        request_id=105,
    )
    assert not bad_desc.get("isError")
    missing_desc = _mcp_call(
        client,
        token,
        "describe_platform_api_operation",
        {"method": "GET", "path": "/api/not-exists"},
        request_id=106,
    )
    assert missing_desc["isError"] is True


def test_mcp_read_tools_cover_platform_domains(auth_app):
    _app, client = auth_app
    _setup_admin(client)
    token, _ = _new_token(client, ["read", "write", "agent"])
    client.cookies.clear()

    no_arg_reads = [
        "platform_overview",
        "get_dashboard",
        "get_platform_health",
        "get_detailed_health",
        "get_system_info",
        "get_storage",
        "list_gpus",
        "list_tmux_sessions",
        "get_training_schema",
        "get_settings",
        "list_audit_logs",
        "list_datasets",
        "list_models",
        "list_runs",
        "list_split_presets",
        "list_model_assets",
        "list_model_asset_groups",
        "list_groups",
        "list_comparisons",
        "list_papers",
        "list_papers",
        "paper_duplicates",
        "knowledge_graph",
        "list_team",
        "get_my_profile",
        "get_my_quota",
        "get_notification_settings",
        "list_api_tokens",
        "get_external_agent_config",
        "get_llm_config",
        "list_agent_tasks",
        "list_chat_sessions",
        "list_users",
        "get_benchmarks",
        "get_leaderboard",
    ]
    for index, name in enumerate(no_arg_reads, start=200):
        result = _mcp_call(client, token, name, {}, request_id=index)
        assert not result.get("isError"), (name, result)

    # Query-filtered reads use OpenAPI-derived query parameter schemas.
    search = _tool_data(
        _mcp_call(client, token, "global_search", {"q": "toy"}, request_id=250)
    )
    assert isinstance(search, dict)
    export = _mcp_call(
        client,
        token,
        "export_benchmarks",
        {"format": "csv"},
        request_id=251,
    )
    assert not export.get("isError")
    assert "text" in export["structuredContent"] or export["structuredContent"] == {}

    # Viewer can read through MCP but admin tools return explicit HTTP 403 errors.
    _login(client)
    created = client.post(
        "/api/users",
        json={
            "username": "viewer-read",
            "display_name": "Viewer Read",
            "password": VIEWER_PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text
    client.cookies.clear()
    _login(client, "viewer-read", VIEWER_PASSWORD)
    viewer_token, _ = _new_token(client, ["read", "write", "agent"])
    client.cookies.clear()
    viewer_settings = _mcp_call(
        client, viewer_token, "get_settings", {}, request_id=252
    )
    assert viewer_settings["isError"] is True
    assert "管理员" in viewer_settings["content"][0]["text"] or "403" in viewer_settings["content"][0]["text"]
    viewer_dashboard = _mcp_call(
        client, viewer_token, "get_dashboard", {}, request_id=253
    )
    assert not viewer_dashboard.get("isError")


def test_mcp_dataset_upload_split_spectrum_map_and_cleanup(
    auth_app, synthetic_dataset
):
    import base64

    _app, client = auth_app
    _setup_admin(client)
    token, _ = _new_token(client, ["read", "write", "agent"])
    client.cookies.clear()

    cube = base64.b64encode((synthetic_dataset / "toy_cube.mat").read_bytes()).decode("ascii")
    gt = base64.b64encode((synthetic_dataset / "toy_gt.mat").read_bytes()).decode("ascii")
    uploaded = _tool_data(
        _mcp_call(
            client,
            token,
            "upload_dataset",
            {
                "name": "MCP Toy",
                "slug": "mcp-toy",
                "files": [
                    {"filename": "toy_cube.mat", "content_base64": cube},
                    {"filename": "toy_gt.mat", "content_base64": gt},
                ],
            },
            request_id=300,
        )
    )
    assert uploaded["slug"] == "mcp-toy"
    version = uploaded["latest_version"]
    assert version["classes"] == 4
    version_id = version["id"]
    dataset_id = uploaded["id"]

    split = _tool_data(
        _mcp_call(
            client,
            token,
            "create_split",
            {
                "version_id": version_id,
                "method": "ratio",
                "train_ratio": 0.4,
                "val_ratio": 0.2,
                "test_ratio": 0.4,
                "seed": 7,
                "use_train_as_val": False,
            },
            request_id=301,
        )
    )
    split_id = split["id"]
    assert split["method"] == "ratio"

    versions_payload = _tool_data(
        _mcp_call(
            client,
            token,
            "list_dataset_versions",
            {"dataset_id": dataset_id},
            request_id=302,
        )
    )
    versions = versions_payload["items"] if isinstance(versions_payload, dict) else versions_payload
    assert any(item["id"] == version_id for item in versions)
    version_detail = _tool_data(
        _mcp_call(
            client,
            token,
            "get_dataset_version",
            {"version_id": version_id},
            request_id=303,
        )
    )
    assert version_detail["shape"] == [24, 24, 20]
    vfiles_payload = _tool_data(
        _mcp_call(
            client,
            token,
            "list_dataset_version_files",
            {"version_id": version_id},
            request_id=304,
        )
    )
    vfiles = vfiles_payload["items"] if isinstance(vfiles_payload, dict) else vfiles_payload
    cube_file = next(item for item in vfiles if item["relative_path"] == "toy_cube.mat")
    assert any(item["relative_path"] == "toy_cube.mat" for item in vfiles)
    meta = _tool_data(
        _mcp_call(
            client,
            token,
            "get_file_meta",
            {"file_id": cube_file["file_id"]},
            request_id=317,
        )
    )
    assert meta["filename"] == "toy_cube.mat"
    downloaded = _mcp_call(
        client,
        token,
        "download_file",
        {"file_id": cube_file["file_id"]},
        request_id=318,
    )
    assert not downloaded.get("isError"), downloaded
    downloaded_bytes = base64.b64decode(
        downloaded["structuredContent"]["content_base64"]
    )
    assert downloaded_bytes == (synthetic_dataset / "toy_cube.mat").read_bytes()

    spectrum = _tool_data(
        _mcp_call(
            client,
            token,
            "get_pixel_spectrum",
            {"version_id": version_id, "x": 5, "y": 5},
            request_id=305,
        )
    )
    assert isinstance(spectrum, dict)
    assert len(spectrum.get("values") or []) == 20

    split_map = _mcp_call(
        client,
        token,
        "get_split_map",
        {"version_id": version_id, "split_id": split_id},
        request_id=306,
    )
    assert not split_map.get("isError"), split_map
    image_meta = split_map["structuredContent"]
    assert image_meta["content_type"] == "image/png"
    png = base64.b64decode(image_meta["content_base64"])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert any(block.get("type") == "image" for block in split_map["content"])

    # Dataset patch + run creation/cancel + light bundle export via MCP.
    _tool_data(
        _mcp_call(
            client,
            token,
            "update_dataset",
            {"dataset_id": dataset_id, "description": "updated by external agent"},
            request_id=307,
        )
    )
    dataset = _tool_data(
        _mcp_call(
            client,
            token,
            "get_dataset",
            {"dataset_id": dataset_id},
            request_id=308,
        )
    )
    assert dataset["description"] == "updated by external agent"

    models_payload = _tool_data(
        _mcp_call(client, token, "list_models", {}, request_id=309)
    )
    models = models_payload["items"] if isinstance(models_payload, dict) else models_payload
    mlp = next(item for item in models if item["slug"] == "mlp")
    created = _tool_data(
        _mcp_call(
            client,
            token,
            "create_run",
            {
                "dataset_version_id": version_id,
                "split_id": split_id,
                "model_id": mlp["id"],
                "params": {"epochs": 1, "batch_size": 8, "lr": 0.01},
                "seed": 42,
                "device": "cpu",
                "tags": ["mcp"],
            },
            request_id=310,
        )
    )
    run_id = created["runs"][0]["id"]
    assert created["runs"][0]["status"] == "queued"
    got = _tool_data(
        _mcp_call(client, token, "get_run", {"run_id": run_id}, request_id=311)
    )
    assert got["id"] == run_id
    cancelled = _tool_data(
        _mcp_call(client, token, "cancel_run", {"run_id": run_id}, request_id=312)
    )
    assert cancelled["status"] == "cancelled"

    bundle = _mcp_call(
        client, token, "download_run_bundle", {"run_id": run_id}, request_id=313
    )
    assert not bundle.get("isError"), bundle
    assert bundle["structuredContent"]["content_type"] == "application/zip"
    assert base64.b64decode(bundle["structuredContent"]["content_base64"]).startswith(b"PK")
    full = _mcp_call(
        client,
        token,
        "download_run_bundle",
        {"run_id": run_id, "include_checkpoints": True},
        request_id=314,
    )
    assert full["isError"] is True
    assert "include_checkpoints" in full["content"][0]["text"]

    # Delete split and dataset via tools.
    _tool_data(
        _mcp_call(client, token, "delete_split", {"split_id": split_id}, request_id=315)
    )
    _tool_data(
        _mcp_call(
            client, token, "delete_dataset", {"dataset_id": dataset_id}, request_id=316
        )
    )


def test_mcp_generic_api_request_and_protection(auth_app):
    import base64

    _app, client = auth_app
    _setup_admin(client)
    agent_token, _ = _new_token(client, ["read", "write", "agent"])
    read_token, _ = _new_token(client, ["read", "agent"])
    client.cookies.clear()

    models = _tool_data(
        _mcp_call(
            client,
            agent_token,
            "platform_api_request",
            {"method": "GET", "path": "/api/models"},
            request_id=400,
        )
    )
    assert isinstance(models["items"], list)

    me = _tool_data(
        _mcp_call(
            client,
            agent_token,
            "platform_api_request",
            {"method": "GET", "path": "/api/auth/me"},
            request_id=401,
        )
    )
    assert me["user"]["username"] == "admin"

    # JSON body + admin endpoint through generic request.
    created_user = _tool_data(
        _mcp_call(
            client,
            agent_token,
            "platform_api_request",
            {
                "method": "POST",
                "path": "/api/users",
                "body": {
                    "username": "agent-created",
                    "display_name": "Agent Created",
                    "password": "StrongPass123!",
                    "role": "researcher",
                },
            },
            request_id=402,
        )
    )
    assert created_user["user"]["username"] == "agent-created"
    users = _tool_data(
        _mcp_call(
            client,
            agent_token,
            "list_users",
            {},
            request_id=403,
        )
    )
    assert any(item["username"] == "agent-created" for item in users["items"])

    # Query params and text responses.
    papers = _tool_data(
        _mcp_call(
            client,
            agent_token,
            "platform_api_request",
            {
                "method": "GET",
                "path": "/api/papers",
                "query": {"q": "no-such-paper-xyz", "limit": 5},
            },
            request_id=404,
        )
    )
    assert papers["items"] == []

    notifications = _tool_data(
        _mcp_call(
            client,
            agent_token,
            "platform_api_request",
            {
                "method": "PUT",
                "path": "/api/auth/notifications",
                "body": {"email": "agent@example.com"},
            },
            request_id=405,
        )
    )
    assert notifications["email"] == "agent@example.com"

    # Multipart forwarding uses binary content_base64.
    bad_upload = _mcp_call(
        client,
        agent_token,
        "platform_api_request",
        {
            "method": "POST",
            "path": "/api/papers/upload",
            "files": [
                {
                    "field": "file",
                    "filename": "not-a-pdf.txt",
                    "content_base64": base64.b64encode(b"hello").decode("ascii"),
                }
            ],
        },
        request_id=406,
    )
    assert bad_upload["isError"] is True
    assert "仅支持上传 PDF 文件" in bad_upload["content"][0]["text"]

    # Excluded endpoints and malformed paths are rejected before calling.
    for index, args in enumerate(
        [
            {"method": "POST", "path": "/api/mcp"},
            {"method": "GET", "path": "/api/v1/mcp"},
            {"method": "GET", "path": "/api/runs/1/events"},
            {"method": "GET", "path": "/api/files/1"},
            {"method": "GET", "path": "/api/runs/1/bundle"},
            {
                "method": "POST",
                "path": "/api/agent/gateway/v1/chat/completions",
            },
            {"method": "GET", "path": "/api/../etc/passwd"},
            {"method": "GET", "path": "/etc/passwd"},
            {"method": "TRACE", "path": "/api/models"},
        ],
        start=410,
    ):
        result = _mcp_call(
            client,
            agent_token,
            "platform_api_request",
            args,
            request_id=index,
        )
        assert result["isError"] is True, args

    # Read-only token can perform generic GET but not generic writes.
    read_me = _tool_data(
        _mcp_call(
            client,
            read_token,
            "platform_api_request",
            {"method": "GET", "path": "/api/auth/me"},
            request_id=420,
        )
    )
    assert read_me["user"]["username"] == "admin"
    read_write = _mcp_call(
        client,
        read_token,
        "platform_api_request",
        {
            "method": "PUT",
            "path": "/api/auth/notifications",
            "body": {"email": "x@example.com"},
        },
        request_id=421,
    )
    assert read_write["isError"] is True
    assert "write" in read_write["content"][0]["text"]

    # Admin-only endpoint is enforced for a viewer through the generic proxy too.
    _login(client)
    created = client.post(
        "/api/users",
        json={
            "username": "viewer-generic",
            "display_name": "Viewer Generic",
            "password": VIEWER_PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text
    client.cookies.clear()
    _login(client, "viewer-generic", VIEWER_PASSWORD)
    viewer_token, _ = _new_token(client, ["read", "write", "agent"])
    client.cookies.clear()
    viewer_admin = _mcp_call(
        client,
        viewer_token,
        "platform_api_request",
        {
            "method": "POST",
            "path": "/api/users",
            "body": {
                "username": "nope",
                "display_name": "Nope",
                "password": "StrongPass123!",
                "role": "researcher",
            },
        },
        request_id=422,
    )
    assert viewer_admin["isError"] is True
    assert "只读用户" in viewer_admin["content"][0]["text"] or "403" in viewer_admin["content"][0]["text"]


def test_external_config_requires_editor(auth_app):
    _app, client = auth_app
    _setup_admin(client)
    _login(client)
    created = client.post(
        "/api/users",
        json={
            "username": "viewer2",
            "display_name": "Viewer 2",
            "password": VIEWER_PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text
    client.cookies.clear()
    _login(client, "viewer2", VIEWER_PASSWORD)
    blocked = client.get("/api/agent/external/config")
    assert blocked.status_code == 403
    assert "只读用户" in blocked.json()["detail"]


def test_mcp_stdio_bridge(monkeypatch):
    sdk_dir = Path(__file__).resolve().parents[1] / "sdk"
    if str(sdk_dir) not in sys.path:
        sys.path.insert(0, str(sdk_dir))
    import hsi_mcp

    seen: list[dict] = []
    responses: list[object] = []

    class FakeHTTPResponse:
        def __init__(self, status, raw):
            self.status = status
            self._raw = raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self._raw

    def opener(request, timeout=None):
        seen.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "auth": request.headers.get("Authorization"),
                "body": json.loads(request.data.decode("utf-8")),
                "timeout": timeout,
            }
        )
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    bridge = hsi_mcp.PlatformMcpBridge(
        base_url="https://hsi.example.com/", token="hsi_pat_test", opener=opener
    )
    assert bridge.endpoint == "https://hsi.example.com/api/mcp"

    responses.append(FakeHTTPResponse(200, b'{"jsonrpc":"2.0","id":1,"result":{}}'))
    out = bridge.handle_line('{"jsonrpc":"2.0","id":1,"method":"ping"}')
    assert json.loads(out)["result"] == {}
    assert seen[-1]["url"] == "https://hsi.example.com/api/mcp"
    assert seen[-1]["auth"] == "Bearer hsi_pat_test"
    assert seen[-1]["body"]["method"] == "ping"

    # 202 empty notification produces no stdout.
    responses.append(FakeHTTPResponse(202, b""))
    assert bridge.handle_line('{"jsonrpc":"2.0","method":"notifications/initialized"}') is None

    # malformed JSON stays local.
    err = json.loads(bridge.handle_line("{bad"))
    assert err["error"]["code"] == -32700

    # HTTP error becomes a JSON-RPC error with the platform detail.
    import urllib.error

    def fake_http_error():
        return urllib.error.HTTPError(
            "https://hsi.example.com/api/mcp",
            403,
            "Forbidden",
            {},
            None,
        )

    class ErrBody:
        def read(self):
            return b'{"detail":"API Token \\u7f3a\\u5c11 agent \\u6743\\u9650"}'

    http_error = fake_http_error()
    http_error.read = lambda: ErrBody().read()
    responses.append(http_error)
    err = json.loads(bridge.handle_line('{"jsonrpc":"2.0","id":2,"method":"tools/list"}'))
    assert err["id"] == 2
    assert err["error"]["code"] == -32000
    assert "HTTP 403" in err["error"]["message"]
    assert "agent" in err["error"]["message"]

    # stdout loop handles multiple lines and ignores notifications.
    import io

    responses.extend(
        [
            FakeHTTPResponse(200, b'{"jsonrpc":"2.0","id":3,"result":{}}'),
            FakeHTTPResponse(202, b""),
        ]
    )
    stdin = io.StringIO(
        '{"jsonrpc":"2.0","id":3,"method":"ping"}\n'
        '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
    )
    stdout = io.StringIO()
    assert bridge.run(stdin=stdin, stdout=stdout) == 0
    lines = [line for line in stdout.getvalue().splitlines() if line]
    assert len(lines) == 1
    assert json.loads(lines[0])["id"] == 3

    # Environment resolution aliases.
    monkeypatch.setenv("HSI_API_URL", "http://env.example:8010/")
    monkeypatch.setenv("HSI_API_TOKEN", "hsi_pat_env")
    env_bridge = hsi_mcp.PlatformMcpBridge()
    assert env_bridge.endpoint == "http://env.example:8010/api/mcp"
    assert env_bridge.token == "hsi_pat_env"
