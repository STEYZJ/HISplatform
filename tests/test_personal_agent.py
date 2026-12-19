from __future__ import annotations

import json
import os
import sys
from pathlib import Path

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
        return json.dumps(
            self._payload if self._payload is not None else {},
            ensure_ascii=False,
        )

    def json(self):
        if self._payload is None:
            raise ValueError("no json payload")
        return self._payload


def _openai_response(content: str, *, prompt=100, completion=20):
    return FakeResponse(
        payload={
            "id": "req-personal",
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
            },
        }
    )


def _patch_llm_sequence(monkeypatch, responses):
    from hsi_platform.services.agent import llm_client

    queue = list(responses)
    calls = []

    class Client:
        def __init__(self, *args, **kwargs):
            self.init_kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def post(self, url, headers=None, json=None):
            calls.append({"url": url, "headers": headers, "json": json})
            if not queue:
                raise AssertionError("没有预设的 LLM 响应")
            response = queue.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

    monkeypatch.setattr(llm_client.httpx, "Client", Client)
    return calls


def _create_user(session, username, role="researcher"):
    from hsi_platform.models import User

    user = User(
        username=username,
        display_name=username.title(),
        password_hash="x",
        role=role,
        is_active=True,
    )
    session.add(user)
    session.commit()
    return user


def _configure_llm(session, user_id, api_key="sk-personal-secret-1234"):
    from hsi_platform.services.agent.llm_config import upsert_config

    return upsert_config(
        session,
        user_id,
        {
            "provider": "deepseek",
            "model": "deepseek-chat",
            "api_key": api_key,
            "monthly_budget": 10,
        },
    )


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


def _login(client, username, password=PASSWORD):
    return client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )


def test_tool_path_whitelist_cli_and_json_parsing(isolated_platform, monkeypatch):
    from hsi_platform.services.agent import personal_agent

    root = isolated_platform
    adapters = root / "adapters"
    adapters.mkdir(exist_ok=True)
    (adapters / "ok.txt").write_text("hello 世界", encoding="utf-8")
    (adapters / "binary.bin").write_bytes(b"\x00\x01\x02")
    (adapters / "foo.db").write_text("db", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("secret", encoding="utf-8")
    (root / ".env").write_text("SECRET=1", encoding="utf-8")
    (root / "var").mkdir(exist_ok=True)
    (root / "var" / "hsi.db").write_text("db", encoding="utf-8")
    (root / "var" / "agent-llm.key").write_text("key", encoding="utf-8")
    outside = root.parent / "outside.txt"
    outside.write_text("outside-secret", encoding="utf-8")
    os.symlink(outside, adapters / "escape.txt")
    os.symlink(root / ".env", adapters / "env-link")

    listed = personal_agent.execute_tool(
        "list_files", {"path": "adapters"}, root_dir=root
    )
    assert listed["ok"] is True
    paths = {item["path"] for item in listed["entries"]}
    assert "adapters/ok.txt" in paths
    assert all("foo.db" not in item and "escape.txt" not in item for item in paths)
    assert all("env-link" not in item for item in paths)

    read = personal_agent.execute_tool(
        "read_file", {"path": "adapters/ok.txt"}, root_dir=root
    )
    assert read["ok"] is True
    assert read["content"] == "hello 世界"
    assert read["truncated"] is False

    binary = personal_agent.execute_tool(
        "read_file", {"path": "adapters/binary.bin"}, root_dir=root
    )
    assert binary["ok"] is False
    assert "二进制" in binary["error"]

    for path in (
        "../outside.txt",
        "/etc/passwd",
        "adapters/../../outside.txt",
        ".git/config",
        ".env",
        "var/hsi.db",
        "var/agent-llm.key",
        "adapters/foo.db",
        "adapters/escape.txt",
        "adapters/env-link",
    ):
        result = personal_agent.execute_tool(
            "read_file", {"path": path}, root_dir=root
        )
        assert result["ok"] is False, path

    denied = personal_agent.execute_tool(
        "write_file",
        {"path": "adapters/new.txt", "content": "新内容"},
        root_dir=root,
        allow_write=False,
    )
    assert denied["ok"] is False
    assert "不允许" in denied["error"]
    assert not (adapters / "new.txt").exists()

    written = personal_agent.execute_tool(
        "write_file",
        {"path": "adapters/new.txt", "content": "新内容"},
        root_dir=root,
        allow_write=True,
        allowed_write_roots=[adapters],
    )
    assert written["ok"] is True
    assert written["bytes"] == len("新内容".encode("utf-8"))
    assert (adapters / "new.txt").read_text(encoding="utf-8") == "新内容"

    for path, content in (
        ("backend/x.py", "x"),
        ("../evil.txt", "x"),
        ("adapters/.env", "x"),
        ("adapters/foo.db", "x"),
        ("adapters/escape.txt", "x"),
        ("adapters/new.txt", "a" * (500 * 1024 + 1)),
    ):
        result = personal_agent.execute_tool(
            "write_file",
            {"path": path, "content": content},
            root_dir=root,
            allow_write=True,
            allowed_write_roots=[adapters],
        )
        assert result["ok"] is False, path
    assert outside.read_text(encoding="utf-8") == "outside-secret"

    bad_cli_args = (
        [],
        ["prune"],
        ["overview\r\n"],
        ["overview", "bad\x00arg"],
        ["overview"] + ["x"] * 20,
        ["overview", "x" * 501],
        ["overview", 1],
    )
    for args in bad_cli_args:
        result = personal_agent.execute_tool(
            "run_cli", {"args": args}, root_dir=root
        )
        assert result["ok"] is False, args

    captured = {}

    class Completed:
        returncode = 0
        stdout = "ok\n"
        stderr = ""

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return Completed()

    monkeypatch.setattr(personal_agent.subprocess, "run", fake_run)
    cli = personal_agent.execute_tool(
        "run_cli", {"args": ["overview"]}, root_dir=root
    )
    assert cli["ok"] is True
    assert cli["stdout"] == "ok\n"
    command = captured["command"]
    assert command == [sys.executable, "-m", "hsi_platform.cli", "overview"]
    kwargs = captured["kwargs"]
    assert kwargs["cwd"] == str(root)
    assert kwargs["shell"] is False
    assert kwargs["timeout"] == 120
    assert str(root / "backend") in kwargs["env"]["PYTHONPATH"]

    class LongCompleted:
        returncode = 0
        stdout = "x" * 13000
        stderr = "y" * 13000

    monkeypatch.setattr(
        personal_agent.subprocess,
        "run",
        lambda *args, **kwargs: LongCompleted(),
    )
    truncated = personal_agent.execute_tool(
        "run_cli", {"args": ["health"]}, root_dir=root
    )
    assert len(truncated["stdout"]) <= 12000
    assert len(truncated["stderr"]) <= 12000

    parsed = personal_agent.parse_json_action(
        'prefix ```json\n{"action":"finish","summary":"a}b"}\n```'
    )
    assert parsed == {"action": "finish", "summary": "a}b"}
    assert personal_agent.parse_json_action("not json at all") is None


def test_tool_loop_finish_usage_correction_and_plain_text(
    isolated_platform, monkeypatch
):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.agent import personal_agent

    root = isolated_platform
    adapters = root / "adapters"
    adapters.mkdir(exist_ok=True)
    (adapters / "hello.txt").write_text("hello", encoding="utf-8")

    session = get_session_factory()()
    try:
        user = _create_user(session, "loop-user")
        recorded = []
        responses = [
            "我需要先检查一下文件",  # 非 JSON：应纠正一次
            json.dumps({"action": "list_files", "path": "adapters"}),
            json.dumps(
                {
                    "action": "finish",
                    "status": "succeeded",
                    "summary": "目录已检查",
                    "changed": {"adapters/hello.txt": "checked"},
                },
                ensure_ascii=False,
            ),
        ]

        def fake_chat(session_, user_id_, messages, **kwargs):
            recorded.append(
                {
                    "user_id": user_id_,
                    "messages": [dict(item) for item in messages],
                    **kwargs,
                }
            )
            return {
                "content": responses.pop(0),
                "provider": "deepseek",
                "model": "deepseek-chat",
                "usage": {
                    "provider": "deepseek",
                    "model": "deepseek-chat",
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "input_cost": 0.001,
                    "output_cost": 0.002,
                    "total_cost": 0.003,
                    "currency": "CNY",
                },
                "usage_event_id": 1,
                "latency_ms": 1,
                "estimated": False,
            }

        monkeypatch.setattr(personal_agent, "chat_completion", fake_chat)
        outcome = personal_agent.run_tool_loop(
            session,
            user.id,
            [
                {"role": "system", "content": "系统"},
                {"role": "user", "content": "任务"},
            ],
            operation="task:test",
            allowed_read_roots=[root],
            root_dir=root,
            allow_plain_text=False,
        )
        assert outcome["status"] == "succeeded"
        assert outcome["summary"] == "目录已检查"
        assert outcome["changed"] == {"adapters/hello.txt": "checked"}
        assert outcome["steps"] == 3
        assert outcome["provider"] == "deepseek"
        assert outcome["model"] == "deepseek-chat"
        assert outcome["usage"]["prompt_tokens"] == 30
        assert outcome["usage"]["completion_tokens"] == 15
        assert outcome["usage"]["total_tokens"] == 45
        assert outcome["usage"]["total_cost"] == pytest.approx(0.009)
        assert len(outcome["operations"]) == 1
        assert outcome["operations"][0]["action"] == "list_files"
        assert outcome["operations"][0]["ok"] is True
        assert len(recorded) == 3
        assert all(call["user_id"] == user.id for call in recorded)
        assert all(call["operation"] == "task:test" for call in recorded)
        assert all(call["task_id"] is None for call in recorded)
        assert all(call["temperature"] == 0.2 for call in recorded)
        assert all(call["max_tokens"] == 2000 for call in recorded)
        assert "JSON" in recorded[1]["messages"][-1]["content"]
        assert any(
            item["role"] == "user" and item["content"].startswith("工具结果：")
            for item in recorded[2]["messages"]
        )

        responses.extend(["完全不是 JSON", "仍然不是 JSON"])
        failed = personal_agent.run_tool_loop(
            session,
            user.id,
            [{"role": "user", "content": "任务"}],
            operation="task:test",
            root_dir=root,
            allow_plain_text=False,
        )
        assert failed["status"] == "failed"
        assert failed["error"] == "模型未返回合法 JSON 动作"
        assert len(recorded) == 5

        responses.append("这是直接的中文回答")
        plain = personal_agent.run_tool_loop(
            session,
            user.id,
            [{"role": "user", "content": "你好"}],
            operation="chat",
            root_dir=root,
            allow_plain_text=True,
        )
        assert plain["status"] == "succeeded"
        assert plain["content"] == "这是直接的中文回答"
        assert plain["summary"] == "这是直接的中文回答"
        assert plain["operations"] == []
        assert plain["usage"]["total_tokens"] == 15
    finally:
        session.close()


def test_personal_task_worker_uses_user_api_and_ledger(
    isolated_platform, monkeypatch
):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentTask, AgentUsageEvent
    from hsi_platform.services.agent import task_queue

    root = isolated_platform
    adapters = root / "adapters"
    adapters.mkdir(exist_ok=True)
    (adapters / "sample.txt").write_text("sample content", encoding="utf-8")

    session = get_session_factory()()
    try:
        user = _create_user(session, "alice")
        _configure_llm(session, user.id)
        task = AgentTask(
            kind="literature",
            title="补全文献",
            target_type="paper",
            target_id=1,
            status="queued",
            input_json=json.dumps({"paper_id": 1}),
            created_by=user.id,
        )
        session.add(task)
        session.commit()
        task_id = task.id
        user_id = user.id
    finally:
        session.close()

    calls = _patch_llm_sequence(
        monkeypatch,
        [
            _openai_response(
                json.dumps({"action": "list_files", "path": "adapters"})
            ),
            _openai_response(
                json.dumps(
                    {"action": "read_file", "path": "adapters/sample.txt"}
                )
            ),
            _openai_response(
                json.dumps(
                    {
                        "action": "finish",
                        "status": "succeeded",
                        "summary": "已读取样例文件",
                        "changed": {"checked": "adapters/sample.txt"},
                    },
                    ensure_ascii=False,
                )
            ),
        ],
    )

    def forbidden_zcode(task_id_):
        raise AssertionError("配置个人 API 时不应调用 ZCode")

    monkeypatch.setattr(task_queue, "run_task", forbidden_zcode)
    worker = task_queue.AgentTaskWorker()
    assert worker.run_once() is True
    assert len(calls) == 3

    session = get_session_factory()()
    try:
        task = session.get(AgentTask, task_id)
        assert task is not None
        assert task.status == "succeeded"
        assert task.error == ""
        result = json.loads(task.result_json)
        assert result["agent"] == "personal-llm"
        assert result["provider"] == "deepseek"
        assert result["model"] == "deepseek-chat"
        assert result["summary"] == "已读取样例文件"
        assert result["changed"] == {"checked": "adapters/sample.txt"}
        assert result["usage"]["total_tokens"] == 360
        assert [item["action"] for item in result["operations"]] == [
            "list_files",
            "read_file",
        ]
        assert result["log"] == f"var/work/agent/tasks/{task_id}/agent.log"
        assert not Path(result["log"]).is_absolute()

        task_directory = root / "var" / "work" / "agent" / "tasks" / str(task_id)
        assert (task_directory / "spec.md").is_file()
        assert (task_directory / "context.json").is_file()
        assert (task_directory / "agent.log").is_file()
        saved = json.loads(
            (task_directory / "result.json").read_text(encoding="utf-8")
        )
        assert saved["status"] == "succeeded"
        assert saved["agent"] == "personal-llm"

        events = session.scalars(
            select(AgentUsageEvent)
            .where(AgentUsageEvent.task_id == task_id)
            .order_by(AgentUsageEvent.id)
        ).all()
        assert len(events) == 3
        for event in events:
            assert event.user_id == user_id
            assert event.task_id == task_id
            assert event.operation == "task:literature"
            assert event.status == "ok"
            assert "sk-personal-secret-1234" not in event.error
        assert sum(event.total_tokens for event in events) == 360
    finally:
        session.close()


def test_chat_api_full_flow(api_auth, isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import (
        AgentChatMessage,
        AgentChatSession,
        AgentUsageEvent,
        User,
    )

    client = api_auth
    _setup_admin(client)
    root = isolated_platform
    adapters = root / "adapters"
    adapters.mkdir(exist_ok=True)
    (adapters / "demo.txt").write_text("demo", encoding="utf-8")

    session = get_session_factory()()
    try:
        admin = session.scalar(select(User).where(User.username == "admin"))
        admin_id = admin.id
    finally:
        session.close()

    saved = client.put(
        "/api/agent/llm/config",
        json={
            "provider": "deepseek",
            "model": "deepseek-chat",
            "api_key": "sk-chat-secret-1234",
            "monthly_budget": 5,
        },
    )
    assert saved.status_code == 200, saved.text

    calls = _patch_llm_sequence(
        monkeypatch,
        [
            _openai_response(
                json.dumps({"action": "list_files", "path": "adapters"}),
                prompt=100,
                completion=20,
            ),
            _openai_response(
                json.dumps(
                    {
                        "action": "finish",
                        "status": "succeeded",
                        "summary": "已查看 adapters 目录。",
                        "changed": {},
                    },
                    ensure_ascii=False,
                ),
                prompt=200,
                completion=30,
            ),
        ],
    )
    created = client.post("/api/agent/chat/sessions", json={"title": ""})
    assert created.status_code == 200, created.text
    created_body = created.json()
    session_id = created_body["id"]
    assert created_body["title"] == "新对话"
    assert created_body["provider"] == "deepseek"
    assert created_body["model"] == "deepseek-chat"
    assert created_body["message_count"] == 0
    assert created_body["created_at"]
    assert created_body["updated_at"]

    content = "帮我看看 adapters 目录里的文件"
    sent = client.post(
        f"/api/agent/chat/sessions/{session_id}/messages",
        json={"content": content},
    )
    assert sent.status_code == 200, sent.text
    sent_body = sent.json()
    assert sent_body["session"]["title"] == content[:40]
    assert sent_body["session"]["message_count"] == 2
    assert sent_body["user_message"]["role"] == "user"
    assert sent_body["user_message"]["content"] == content
    assert sent_body["user_message"]["operations"] == []
    assert sent_body["user_message"]["usage"] == {}
    reply = sent_body["reply"]
    assert reply["role"] == "assistant"
    assert reply["content"] == "已查看 adapters 目录。"
    assert reply["operations"][0]["action"] == "list_files"
    assert reply["operations"][0]["ok"] is True
    assert sent_body["usage"]["prompt_tokens"] == 300
    assert sent_body["usage"]["completion_tokens"] == 50
    assert sent_body["usage"]["total_tokens"] == 350
    assert sent_body["usage"]["provider"] == "deepseek"
    assert reply["usage"]["total_tokens"] == 350
    assert len(calls) == 2
    assert "平台内嵌智能体" in calls[0]["json"]["messages"][0]["content"]
    assert any(
        item["content"].startswith("工具结果：")
        for item in calls[1]["json"]["messages"]
    )

    listed = client.get("/api/agent/chat/sessions")
    assert listed.status_code == 200, listed.text
    listed_body = listed.json()
    assert listed_body["total"] == 1
    item = listed_body["items"][0]
    assert item["id"] == session_id
    assert item["message_count"] == 2
    assert item["title"] == content[:40]

    history = client.get(f"/api/agent/chat/sessions/{session_id}/messages")
    assert history.status_code == 200, history.text
    history_body = history.json()
    assert history_body["session"]["id"] == session_id
    assert [row["role"] for row in history_body["items"]] == [
        "user",
        "assistant",
    ]
    assert history_body["items"][1]["content"] == "已查看 adapters 目录。"
    assert history_body["items"][1]["operations"][0]["action"] == "list_files"
    assert history_body["items"][1]["usage"]["total_tokens"] == 350

    # 聊天场景兼容直接纯文本回复。
    _patch_llm_sequence(
        monkeypatch,
        [_openai_response("这是直接回答", prompt=50, completion=10)],
    )
    plain = client.post(
        f"/api/agent/chat/sessions/{session_id}/messages",
        json={"content": "再解释一下"},
    )
    assert plain.status_code == 200, plain.text
    plain_body = plain.json()
    assert plain_body["reply"]["content"] == "这是直接回答"
    assert plain_body["reply"]["operations"] == []
    assert plain_body["reply"]["usage"]["total_tokens"] == 60
    assert plain_body["session"]["message_count"] == 4

    session = get_session_factory()()
    try:
        messages = session.scalars(
            select(AgentChatMessage)
            .where(AgentChatMessage.session_id == session_id)
            .order_by(AgentChatMessage.id)
        ).all()
        assert [row.role for row in messages] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        events = session.scalars(
            select(AgentUsageEvent).where(
                AgentUsageEvent.user_id == admin_id,
                AgentUsageEvent.operation == "chat",
            )
        ).all()
        assert len(events) == 3
        assert all(event.task_id is None for event in events)
        assert all(event.status == "ok" for event in events)
        assert all(
            "sk-chat-secret-1234" not in (event.error or "") for event in events
        )
    finally:
        session.close()

    deleted = client.delete(f"/api/agent/chat/sessions/{session_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert client.get(f"/api/agent/chat/sessions/{session_id}/messages").status_code == 404
    assert client.get("/api/agent/chat/sessions").json()["total"] == 0
    session = get_session_factory()()
    try:
        assert (
            session.scalar(
                select(AgentChatSession).where(AgentChatSession.id == session_id)
            )
            is None
        )
        assert (
            session.scalars(
                select(AgentChatMessage).where(
                    AgentChatMessage.session_id == session_id
                )
            ).all()
            == []
        )
    finally:
        session.close()


def test_chat_api_permissions_ownership_and_missing_config(api_auth):
    client = api_auth
    _setup_admin(client)
    admin_session = client.post(
        "/api/agent/chat/sessions", json={"title": "管理员会话"}
    )
    assert admin_session.status_code == 200, admin_session.text
    admin_session_id = admin_session.json()["id"]

    for username, role in (("viewer", "viewer"), ("other", "researcher")):
        created = client.post(
            "/api/users",
            json={
                "username": username,
                "display_name": username.title(),
                "password": PASSWORD,
                "role": role,
            },
        )
        assert created.status_code == 200, created.text

    assert client.post("/api/auth/logout").status_code == 200
    assert _login(client, "viewer").status_code == 200
    assert client.get("/api/agent/chat/sessions").status_code == 403
    assert client.post("/api/agent/chat/sessions", json={}).status_code == 403
    assert (
        client.get(
            f"/api/agent/chat/sessions/{admin_session_id}/messages"
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/agent/chat/sessions/{admin_session_id}/messages",
            json={"content": "hi"},
        ).status_code
        == 403
    )

    assert client.post("/api/auth/logout").status_code == 200
    assert _login(client, "other").status_code == 200
    assert (
        client.get(
            f"/api/agent/chat/sessions/{admin_session_id}/messages"
        ).status_code
        == 404
    )
    assert (
        client.delete(f"/api/agent/chat/sessions/{admin_session_id}").status_code
        == 404
    )
    assert (
        client.post(
            f"/api/agent/chat/sessions/{admin_session_id}/messages",
            json={"content": "越权消息"},
        ).status_code
        == 404
    )

    # 未配置个人 API 时仍允许创建会话（无请求体也可），但发送消息返回 400，且保留用户消息。
    own = client.post("/api/agent/chat/sessions")
    assert own.status_code == 200, own.text
    own_body = own.json()
    own_id = own_body["id"]
    assert own_body["provider"] == ""
    assert own_body["model"] == ""
    missing = client.post(
        f"/api/agent/chat/sessions/{own_id}/messages",
        json={"content": "没有配置 API 的消息"},
    )
    assert missing.status_code == 400, missing.text
    assert "尚未配置" in missing.json()["detail"]
    history = client.get(f"/api/agent/chat/sessions/{own_id}/messages")
    assert history.status_code == 200
    history_body = history.json()
    assert len(history_body["items"]) == 1
    assert history_body["items"][0]["role"] == "user"
    assert history_body["items"][0]["content"] == "没有配置 API 的消息"
    assert history_body["session"]["title"] == "没有配置 API 的消息"

    assert (
        client.post(
            f"/api/agent/chat/sessions/{own_id}/messages",
            json={"content": ""},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/agent/chat/sessions/{own_id}/messages",
            json={"content": "x" * 20001},
        ).status_code
        == 400
    )


def test_chat_auth_disabled_returns_400(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.get("/api/agent/chat/sessions")
        assert response.status_code == 400, response.text
        assert "多用户认证" in response.json()["detail"]
        created = client.post("/api/agent/chat/sessions", json={})
        assert created.status_code == 400, created.text


def test_task_kind_controlled_cli_and_restart_requeue(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentTask
    from hsi_platform.services.agent import personal_agent, task_queue

    root = isolated_platform
    calls: list[list[str]] = []

    class Completed:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return Completed()

    monkeypatch.setattr(personal_agent.subprocess, "run", fake_run)
    # 默认/聊天仍拒绝写入子命令
    denied = personal_agent.execute_tool(
        "run_cli",
        {"args": ["papers", "enrich", "--id", "1"]},
        root_dir=root,
    )
    assert denied["ok"] is False
    # 指定 literature 任务类型时才允许受控补全/应用，且参数必须合法
    allowed = personal_agent.execute_tool(
        "run_cli",
        {"args": ["papers", "enrich", "--id", "1"]},
        root_dir=root,
        task_kind="literature",
    )
    assert allowed["ok"] is True
    assert calls and calls[-1][-4:] == ["papers", "enrich", "--id", "1"]
    bad_fields = personal_agent.execute_tool(
        "run_cli",
        {"args": ["papers", "apply", "--id", "1", "--fields", "@README.md"]},
        root_dir=root,
        task_kind="literature",
    )
    assert bad_fields["ok"] is False
    bad_bridge = personal_agent.execute_tool(
        "run_cli",
        {"args": ["datasets", "bridge", "--dataset-id", "1"]},
        root_dir=root,
        task_kind="dataset_bridge",
    )
    assert bad_bridge["ok"] is False

    # 服务重启时 running 且 attempts<2 的任务重新排队，达到上限则失败
    session = get_session_factory()()
    try:
        requeue = AgentTask(
            kind="literature",
            title="requeue",
            status="running",
            attempts=1,
        )
        failed = AgentTask(
            kind="literature",
            title="failed",
            status="running",
            attempts=2,
        )
        session.add_all([requeue, failed])
        session.commit()
        requeue_id, failed_id = requeue.id, failed.id
    finally:
        session.close()
    worker = task_queue.AgentTaskWorker()
    worker._reconcile()
    session = get_session_factory()()
    try:
        requeue = session.get(AgentTask, requeue_id)
        failed = session.get(AgentTask, failed_id)
        assert requeue.status == "queued"
        assert requeue.claimed_at is None
        assert failed.status == "failed"
        assert "最大尝试次数" in failed.error
    finally:
        session.close()
