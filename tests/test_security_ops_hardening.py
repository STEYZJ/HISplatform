from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

PASSWORD = "StrongPass123!"


def _auth_client(isolated_platform, monkeypatch, *, extra_env=None):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services.auth import reset_login_limiter

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    for key, value in (extra_env or {}).items():
        monkeypatch.setenv(key, value)
    reset_login_limiter()
    reset_settings_cache()
    app = create_app(start_scheduler=False, start_orca=False)
    return app


def _setup_admin(client):
    response = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


def _create_user(client, username, role="researcher", password=PASSWORD):
    response = client.post(
        "/api/users",
        json={
            "username": username,
            "display_name": username.title(),
            "password": password,
            "role": role,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["user"]


def _login(client, username="admin", password=PASSWORD):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return response


def _logout(client):
    response = client.post("/api/auth/logout")
    assert response.status_code == 200, response.text


def _model_package_zip(slug="hardening_demo") -> bytes:
    adapter = {
        "slug": slug,
        "name": "Hardening Demo",
        "family": "Test",
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "result": {"glob": "**/summary.json", "metrics": {"oa": "OA"}, "scale": 100},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("adapter.yaml", yaml.safe_dump(adapter, allow_unicode=True))
        archive.writestr("train.py", "print('demo')\n")
    return buffer.getvalue()


# --------------------------------------------------------------------------- A


def test_model_import_doctor_require_admin_and_no_overwrite(isolated_platform, monkeypatch):
    app = _auth_client(isolated_platform, monkeypatch)
    with TestClient(app) as client:
        _setup_admin(client)
        _create_user(client, "researcher")
        models = client.get("/api/models").json()
        assert models
        model_id = models[0]["id"]

        _logout(client)
        _login(client, "researcher")
        denied_import = client.post(
            "/api/models/import-package",
            files={
                "file": (
                    "demo.zip",
                    _model_package_zip(),
                    "application/zip",
                )
            },
        )
        assert denied_import.status_code == 403, denied_import.text
        denied_doctor = client.post(f"/api/models/{model_id}/doctor")
        assert denied_doctor.status_code == 403, denied_doctor.text

        _logout(client)
        _login(client)
        imported = client.post(
            "/api/models/import-package",
            files={"file": ("demo.zip", _model_package_zip(), "application/zip")},
        )
        assert imported.status_code == 200, imported.text
        adapter_path = isolated_platform / "adapters" / "imported_hardening-demo.yaml"
        assert adapter_path.is_file()
        original_adapter = adapter_path.read_text(encoding="utf-8")

        overwrite = client.post(
            "/api/models/import-package",
            files={"file": ("demo.zip", _model_package_zip(), "application/zip")},
        )
        assert overwrite.status_code == 409, overwrite.text
        assert adapter_path.read_text(encoding="utf-8") == original_adapter
        assert (isolated_platform / "var" / "model_packages" / "hardening-demo" / "train.py").is_file()

        doctor = client.post(f"/api/models/{model_id}/doctor")
        assert doctor.status_code == 200, doctor.text


def test_doctor_runs_isolated_and_validates_imports(isolated_platform, monkeypatch):
    from hsi_platform.services import adapters

    repo = isolated_platform / "repos" / "doctor-demo"
    repo.mkdir(parents=True)
    (repo / "train.py").write_text("print('ok')\n", encoding="utf-8")
    spec = adapters.AdapterSpec(
        slug="doctor-demo",
        name="Doctor Demo",
        source_path=repo,
        entry="train.py",
        python=sys.executable,
        doctor={"imports": ["json", "math"]},
    )
    monkeypatch.setenv("HISPLATFORM_AGENT_SECRET_KEY", "doctor-secret")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "token-secret")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(adapters.subprocess, "run", fake_run)
    result = adapters.doctor(spec)
    assert result["ok"] is True
    command, kwargs = calls[0]
    assert command[:3] == [sys.executable, "-I", "-c"]
    assert kwargs["env"]["PYTHONNOUSERSITE"] == "1"
    assert "PYTHONPATH" not in kwargs["env"]
    assert "doctor-secret" not in json.dumps(kwargs["env"])
    assert "token-secret" not in json.dumps(kwargs["env"])
    cwd = Path(kwargs["cwd"]).resolve()
    assert cwd != repo.resolve()
    assert repo.resolve() not in cwd.parents

    for bad_imports in (["../evil"], ["pkg/.."], ["os;print(1)"], ["import os"], ["a..b"], [""]):
        calls.clear()
        bad_spec = adapters.AdapterSpec(
            slug="doctor-bad",
            name="Bad",
            source_path=repo,
            entry="train.py",
            python=sys.executable,
            doctor={"imports": bad_imports},
        )
        bad_result = adapters.doctor(bad_spec)
        assert bad_result["ok"] is False, bad_imports
        assert calls == []
        import_check = next(c for c in bad_result["checks"] if c["name"] == "imports")
        assert import_check["ok"] is False


def test_doctor_cannot_import_package_local_module(isolated_platform):
    from hsi_platform.services import adapters

    repo = isolated_platform / "repos" / "doctor-local"
    repo.mkdir(parents=True)
    (repo / "train.py").write_text("print('ok')\n", encoding="utf-8")
    module_name = "_hsi_doctor_local_only_module"
    (repo / f"{module_name}.py").write_text("VALUE = 1\n", encoding="utf-8")
    spec = adapters.AdapterSpec(
        slug="doctor-local",
        name="Doctor Local",
        source_path=repo,
        entry="train.py",
        python=sys.executable,
        doctor={"imports": [module_name]},
    )
    result = adapters.doctor(spec)
    assert result["ok"] is False
    import_check = next(c for c in result["checks"] if c["name"] == "imports")
    assert import_check["ok"] is False


def test_docker_command_isolation_and_extra_args_filtered(isolated_platform):
    from hsi_platform.services.adapters import AdapterSpec, build_docker_command

    source = isolated_platform / "adapters" / "demo"
    source.mkdir(parents=True)
    work_dir = isolated_platform / "var" / "work" / "run_1"
    work_dir.mkdir(parents=True)
    data_root = isolated_platform / "var" / "cache" / "hsi_data"
    data_root.mkdir(parents=True)
    spec = AdapterSpec(
        slug="demo",
        name="Demo",
        source_path=Path("adapters/demo"),
        entry="train.py",
        docker_extra_args=[
            "--privileged",
            "-v",
            "/:/host",
            "--network=host",
            "--ipc=host",
            "--shm-size=1g",
        ],
    )
    command = build_docker_command(
        spec,
        [sys.executable, str(source / "train.py")],
        image="hsi-model-runner:cu118",
        docker_python="/opt/env/bin/python",
        data_root=str(data_root),
        work_dir=work_dir,
        device="cpu",
        extra_args=spec.docker_extra_args,
    )
    for expected in (
        "--network=none",
        "--ipc=private",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=2g",
        "--pids-limit",
        "512",
        "--shm-size=1g",
    ):
        assert expected in command, expected
    for forbidden in ("--privileged", "--network=host", "--ipc=host", "/:/host"):
        assert forbidden not in command, forbidden
    mounts = [command[i + 1] for i, item in enumerate(command) if item == "-v"]
    root_text = str(isolated_platform.resolve())
    assert not any(mount.startswith(root_text + ":" + root_text) for mount in mounts)
    assert f"{source.resolve()}:{source.resolve()}:ro" in mounts
    assert f"{data_root.resolve()}:{data_root.resolve()}:ro" in mounts
    assert f"{work_dir.resolve()}:{work_dir.resolve()}" in mounts
    pythonpath = next(
        command[i + 1]
        for i, item in enumerate(command)
        if item == "-e" and command[i + 1].startswith("PYTHONPATH=")
    )
    assert pythonpath == f"PYTHONPATH={source.resolve()}"


# --------------------------------------------------------------------------- B


def test_personal_agent_blocks_sensitive_var_and_restricts_cli(isolated_platform, monkeypatch):
    from hsi_platform.services.agent import personal_agent

    root = isolated_platform
    adapters_dir = root / "adapters"
    adapters_dir.mkdir(exist_ok=True)
    (adapters_dir / "ok.txt").write_text("ok", encoding="utf-8")
    (adapters_dir / "server.pem").write_text("private", encoding="utf-8")
    sensitive_paths = {
        "var/storage-encryption.key": "enc",
        "var/agent-llm.key": "llm",
        "var/backups/20260101/hsi.db": "db",
        "var/objects/a.bin": "obj",
        "var/cache/x.json": "cache",
        "var/hsi.db": "db",
        "var/logs/api.log": "log",
        "adapters/server.pem": "pem",
        "adapters/foo.db": "db",
        "adapters/.env": "env",
        ".git/config": "git",
        ".env": "env",
    }
    for relative, content in sensitive_paths.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    package_file = root / "var" / "model_packages" / "pkg" / "train.py"
    package_file.parent.mkdir(parents=True, exist_ok=True)
    package_file.write_text("print(1)\n", encoding="utf-8")
    task_dir = root / "var" / "work" / "agent" / "tasks" / "7"
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "spec.md").write_text("task", encoding="utf-8")

    for relative in sensitive_paths:
        result = personal_agent.execute_tool(
            "read_file", {"path": relative}, root_dir=root
        )
        assert result["ok"] is False, relative
    assert personal_agent.execute_tool("list_files", {"path": "var"}, root_dir=root)["ok"] is False
    assert personal_agent.execute_tool(
        "read_file", {"path": "var/model_packages/pkg/train.py"}, root_dir=root
    )["ok"] is True
    assert personal_agent.execute_tool(
        "read_file", {"path": "var/work/agent/tasks/7/spec.md"}, root_dir=root
    )["ok"] is True
    assert personal_agent.execute_tool(
        "write_file",
        {"path": "var/work/agent/tasks/7/result.json", "content": "{}"},
        root_dir=root,
        allow_write=True,
        allowed_write_roots=[task_dir],
    )["ok"] is True

    calls = []

    class Completed:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return Completed()

    monkeypatch.setattr(personal_agent.subprocess, "run", fake_run)
    invalid = [
        ["models", "doctor", "--slug", "x"],
        ["models", "sync"],
        ["papers", "apply", "--id", "1", "--fields", "{}"],
        ["papers", "enrich", "--id", "1"],
        ["datasets", "bridge", "--dataset-id", "1", "--model-id", "1"],
        ["runs", "list"],
        ["models", "analyze", "--slug", "../../etc/passwd"],
        ["models", "analyze", "--slug", "x/y"],
        ["papers", "context", "--id", "../1"],
        ["overview", "extra"],
        ["health", "--bad"],
        ["models", "list", "--extra", "x"],
    ]
    for args in invalid:
        result = personal_agent.execute_tool("run_cli", {"args": args}, root_dir=root)
        assert result["ok"] is False, args
    assert calls == []

    valid = [
        ["overview"],
        ["health"],
        ["models", "list"],
        ["models", "analyze", "--slug", "demo"],
        ["models", "analyze", "--id", "3"],
        ["datasets", "list"],
        ["datasets", "compatibility", "--id", "2"],
        ["papers", "missing", "--limit", "5"],
        ["papers", "context", "--id=4"],
    ]
    for args in valid:
        result = personal_agent.execute_tool("run_cli", {"args": args}, root_dir=root)
        assert result["ok"] is True, (args, result)
        assert calls[-1][0][3:] == args
    assert len(calls) == len(valid)


def test_subprocess_env_sanitized_for_zcode_and_orca(isolated_platform, monkeypatch, tmp_path):
    from hsi_platform.services.agent import zcode_runner

    monkeypatch.setenv("HISPLATFORM_AGENT_SECRET_KEY", "agent-secret")
    monkeypatch.setenv("HISPLATFORM_STORAGE_ENCRYPTION_KEY", "storage-secret")
    monkeypatch.setenv("HISPLATFORM_MINIO_ACCESS_KEY", "minio-access")
    monkeypatch.setenv("HISPLATFORM_MINIO_SECRET_KEY", "minio-secret")
    monkeypatch.setenv("HISPLATFORM_SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("HISPLATFORM_OIDC_CLIENT_SECRET", "oidc-secret")
    monkeypatch.setenv("HISPLATFORM_METRICS_TOKEN", "metrics-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    env = zcode_runner.sanitized_subprocess_env()
    for key in (
        "HISPLATFORM_AGENT_SECRET_KEY",
        "HISPLATFORM_STORAGE_ENCRYPTION_KEY",
        "HISPLATFORM_MINIO_ACCESS_KEY",
        "HISPLATFORM_MINIO_SECRET_KEY",
        "HISPLATFORM_SMTP_PASSWORD",
        "HISPLATFORM_OIDC_CLIENT_SECRET",
        "HISPLATFORM_METRICS_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "OPENAI_API_KEY",
    ):
        assert key not in env, key
    assert env.get("PATH") == os.environ.get("PATH")
    assert env.get("HOME") == os.environ.get("HOME")
    assert env.get("HISPLATFORM_ROOT_DIR") == os.environ.get("HISPLATFORM_ROOT_DIR")

    dump = tmp_path / "orca-env.txt"
    script = tmp_path / "fake_orca.sh"
    script.write_text(
        """#!/usr/bin/env bash
case "$1" in
  --version) echo "fake-orca 1.0" ;;
  status) echo '{"ok":true,"result":{"runtime":{"reachable":false,"state":"not_running"}}}' ;;
  worktree) echo '{"ok":true,"result":{"worktree":{"id":"wt","path":"/tmp/demo"}}}' ;;
  agent) echo '{"ok":true,"result":{"agents":[]}}' ;;
  serve)
    printf '%s|%s|%s|%s' "${HISPLATFORM_AGENT_SECRET_KEY:-}" "${HISPLATFORM_MINIO_SECRET_KEY:-}" "${HISPLATFORM_SMTP_PASSWORD:-}" "${HISPLATFORM_ROOT_DIR:-}" > "$ORCA_TEST_ENV_FILE"
    echo '{"type":"orca_server_ready","schemaVersion":1,"runtimeId":"fake-runtime","boundEndpoint":"ws://127.0.0.1:6798","health":{"buildVersion":"1.0"},"pairing":{"url":"orca://pair?code=SECRET"}}'
    sleep 60 ;;
  *) echo '{"ok":false}' ;;
esac
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_BIN", str(script))
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_MODE", "own")
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_START_TIMEOUT", "10")
    monkeypatch.setenv("ORCA_TEST_ENV_FILE", str(dump))
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services.agent.orca_runtime import OrcaRuntimeManager

    reset_settings_cache()
    manager = OrcaRuntimeManager()
    try:
        manager.start()
        deadline = time.time() + 8
        while time.time() < deadline and manager.snapshot()["phase"] != "ready":
            time.sleep(0.1)
        assert manager.snapshot()["phase"] == "ready", manager.snapshot()
        deadline = time.time() + 5
        while time.time() < deadline and not dump.is_file():
            time.sleep(0.05)
        values = dump.read_text(encoding="utf-8").split("|")
        assert values[0] == ""
        assert values[1] == ""
        assert values[2] == ""
        assert values[3] == str(isolated_platform)
    finally:
        manager.stop()


def test_orca_endpoints_and_proxy_are_admin_only(isolated_platform, monkeypatch):
    app = _auth_client(isolated_platform, monkeypatch)
    with TestClient(app) as client:
        _setup_admin(client)
        _create_user(client, "researcher")
        _create_user(client, "viewer", role="viewer")
        _logout(client)

        _login(client, "researcher")
        for method, path in (
            ("get", "/api/agent/orca/status"),
            ("get", "/api/agent/orca/web"),
            ("post", "/api/agent/orca/setup"),
            ("post", "/api/agent/orca/start"),
            ("post", "/api/agent/orca/stop"),
            ("get", "/agent/orca/proxy-url"),
            ("get", "/api/agent/orca/proxy-url"),
            ("get", "/orca/web-index.html"),
        ):
            response = getattr(client, method)(path)
            assert response.status_code == 403, (method, path, response.text)
        # Researcher agent features remain available.
        assert client.get("/api/agent/llm/config").status_code == 200
        assert client.get("/api/agent/chat/sessions").status_code == 200

        _logout(client)
        _login(client, "viewer")
        assert client.get("/api/agent/orca/status").status_code == 403
        assert client.get("/orca/web-index.html").status_code == 403
        _logout(client)

        assert client.get("/orca/web-index.html").status_code == 401

        _login(client)
        assert client.get("/api/agent/orca/status").status_code == 200


def test_agent_task_retry_requires_owner_or_admin(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import AgentTask, User

    app = _auth_client(isolated_platform, monkeypatch)
    with TestClient(app) as client:
        _setup_admin(client)
        alice = _create_user(client, "alice")
        bob = _create_user(client, "bob")
        session = get_session_factory()()
        try:
            admin = session.scalar(select(User).where(User.username == "admin"))
            admin_task = AgentTask(
                kind="literature",
                title="admin task",
                status="completed",
                created_by=admin.id,
                input_json="{}",
                result_json="{}",
            )
            alice_task = AgentTask(
                kind="literature",
                title="alice task",
                status="completed",
                created_by=alice["id"],
                input_json="{}",
                result_json="{}",
            )
            bob_task = AgentTask(
                kind="literature",
                title="bob task",
                status="completed",
                created_by=bob["id"],
                input_json="{}",
                result_json="{}",
            )
            session.add_all([admin_task, alice_task, bob_task])
            session.commit()
            admin_task_id = admin_task.id
            alice_task_id = alice_task.id
            bob_task_id = bob_task.id
        finally:
            session.close()

        _logout(client)
        _login(client, "alice")
        assert client.post(f"/api/agent/tasks/{admin_task_id}/retry").status_code == 403
        assert client.post(f"/api/agent/tasks/{bob_task_id}/retry").status_code == 403
        assert client.post(f"/api/agent/tasks/{alice_task_id}/retry").status_code == 200

        _logout(client)
        _login(client)
        assert client.post(f"/api/agent/tasks/{admin_task_id}/retry").status_code == 200
        assert client.post(f"/api/agent/tasks/{bob_task_id}/retry").status_code == 200


# --------------------------------------------------------------------------- C


def test_webhook_validation_blocks_ssrf_and_delivery_disables_redirects(
    isolated_platform, monkeypatch
):
    from hsi_platform.services import notifications

    # Direct validation: loopback/private/link-local/reserved/multicast/unknown.
    for url in (
        "http://127.0.0.1/hook",
        "http://localhost:9000/hook",
        "http://10.0.0.5/hook",
        "http://172.16.1.2/hook",
        "http://192.168.1.10/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/hook",
        "http://224.0.0.1/hook",
        "http://0.0.0.0/hook",
        "http://user:pass@93.184.216.34/hook",
        "ftp://93.184.216.34/hook",
        "http://unresolvable.invalid.example/hook",
    ):
        with pytest.raises(ValueError):
            notifications.validate_webhook_url(url)

    assert (
        notifications.validate_webhook_url("https://93.184.216.34/hook?token=abc")
        == "https://93.184.216.34/hook?token=abc"
    )
    monkeypatch.setenv("HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS", "127.0.0.1")
    assert (
        notifications.validate_webhook_url("http://127.0.0.1:9000/hook")
        == "http://127.0.0.1:9000/hook"
    )
    monkeypatch.delenv("HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS")

    # Delivery blocks legacy/private URLs before any HTTP request and disables redirects.
    calls = []

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append({"url": url, "timeout": timeout, **kwargs})
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(notifications.httpx, "post", fake_post)
    payload = {"event": "run_completed", "run_id": 1, "status": "completed"}
    bad = notifications.deliver_run_notification(
        SimpleNamespace(notify_webhook_url="http://127.0.0.1/internal", notify_email=""),
        payload,
        settings=SimpleNamespace(notification_timeout_seconds=2),
    )
    assert bad["webhook"] == "failed"
    assert bad["ok"] is False
    assert calls == []

    good = notifications.deliver_run_notification(
        SimpleNamespace(notify_webhook_url="https://93.184.216.34/hook", notify_email=""),
        payload,
        settings=SimpleNamespace(notification_timeout_seconds=3),
    )
    assert good["webhook"] == "sent"
    assert calls and calls[0]["follow_redirects"] is False
    assert calls[0]["timeout"] == 3

    app = _auth_client(isolated_platform, monkeypatch)
    with TestClient(app) as client:
        _setup_admin(client)
        bad_put = client.put(
            "/api/auth/notifications",
            json={"webhook_url": "http://169.254.169.254/latest/meta-data"},
        )
        assert bad_put.status_code == 400, bad_put.text
        good_put = client.put(
            "/api/auth/notifications",
            json={"webhook_url": "https://93.184.216.34/hook"},
        )
        assert good_put.status_code == 200, good_put.text


def test_file_responses_use_safe_content_types_and_nosniff(isolated_platform):
    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.services import files as file_service
    from hsi_platform.services.files import put_bytes_as_file

    session = get_session_factory()()
    try:
        cases = {
            "html": put_bytes_as_file(
                session,
                "test/evil.html",
                b"<script>alert(1)</script>",
                filename='evil"\r\nX-Injected: 1.html',
                content_type="text/html",
            ),
            "svg": put_bytes_as_file(
                session,
                "test/evil.svg",
                b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>",
                filename="evil.svg",
                content_type="image/svg+xml",
            ),
            "js": put_bytes_as_file(
                session,
                "test/evil.js",
                b"alert(1)",
                filename="evil.js",
                content_type="application/javascript",
            ),
            "html_as_text": put_bytes_as_file(
                session,
                "test/fake.html",
                b"<script>alert(1)</script>",
                filename="fake.html",
                content_type="text/plain",
            ),
            "png": put_bytes_as_file(
                session,
                "test/good.png",
                b"\x89PNG\r\n\x1a\n",
                filename="good.png",
                content_type="image/png",
            ),
            "txt": put_bytes_as_file(
                session,
                "test/note.txt",
                b"hello",
                filename="note.txt",
                content_type="text/plain; charset=utf-8",
            ),
        }
        session.commit()
        ids = {key: record.id for key, record in cases.items()}
    finally:
        session.close()

    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        for key in ("html", "svg", "js", "html_as_text"):
            response = client.get(f"/api/files/{ids[key]}")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("application/octet-stream")
            assert response.headers["content-disposition"].startswith("attachment;")
            assert response.headers["x-content-type-options"] == "nosniff"
        html_response = client.get(f"/api/files/{ids['html']}")
        assert "x-injected" not in html_response.headers
        disposition = html_response.headers["content-disposition"]
        assert "\r" not in disposition and "\n" not in disposition

        png = client.get(f"/api/files/{ids['png']}")
        assert png.headers["content-type"].startswith("image/png")
        assert png.headers["content-disposition"].startswith("inline;")
        assert png.headers["x-content-type-options"] == "nosniff"
        txt = client.get(f"/api/files/{ids['txt']}")
        assert txt.headers["content-type"].startswith("text/plain")
        assert txt.headers["content-disposition"].startswith("inline;")

        download = client.get(f"/api/files/{ids['html']}/download")
        assert download.headers["content-type"].startswith("application/octet-stream")
        assert download.headers["content-disposition"].startswith("attachment;")
        assert download.headers["x-content-type-options"] == "nosniff"

    header = file_service.content_disposition_header(
        "attachment", '../../bad"\r\nname.txt'
    )
    assert header.startswith('attachment; filename="badname.txt"; filename*=UTF-8\'\'')
    assert "\r" not in header and "\n" not in header
    assert "\r" not in file_service.content_disposition_header("inline", "a\r\nb.txt")
    assert "\n" not in file_service.content_disposition_header("inline", "a\r\nb.txt")


def test_llm_budget_reservation_atomic_and_released_on_record_failure(
    isolated_platform, monkeypatch
):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.agent import llm_client
    from hsi_platform.services.agent.llm_config import upsert_config

    # Concurrent check+reserve: only one of two 0.6 reservations fits in 1.0.
    user_id = 987654
    currency = "TST"
    barrier = threading.Barrier(2)
    results = []
    lock = threading.Lock()

    def reserve_worker():
        barrier.wait()
        try:
            amount = llm_client._reserve_budget_atomic(
                user_id, currency, spent=0.0, budget=1.0, amount=0.6
            )
            outcome = ("ok", amount)
        except llm_client.LLMBudgetExceeded:
            outcome = ("budget", 0.0)
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=reserve_worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(item[0] for item in results) == ["budget", "ok"]
    assert llm_client._reserved_budget(user_id, currency) == pytest.approx(0.6)
    llm_client._release_budget(user_id, currency, 0.6)
    assert llm_client._reserved_budget(user_id, currency) == 0.0

    # reserve_gateway_budget shares the same atomic check+reserve.
    monkeypatch.setattr(llm_client, "_month_spent", lambda *args, **kwargs: 0.0)
    fake_config = SimpleNamespace(
        provider="custom",
        model="m",
        currency="GTW",
        monthly_budget=1.0,
        input_price_per_million=600000.0,
        output_price_per_million=0.0,
    )
    results.clear()
    barrier = threading.Barrier(2)

    def gateway_worker():
        barrier.wait()
        try:
            amount = llm_client.reserve_gateway_budget(
                None,
                user_id=user_id + 1,
                config=fake_config,
                prompt_chars=1,
                max_output_tokens=0,
            )
            outcome = ("ok", amount)
        except llm_client.LLMBudgetExceeded:
            outcome = ("budget", 0.0)
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=gateway_worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(item[0] for item in results) == ["budget", "ok"]
    llm_client.release_gateway_budget(user_id + 1, "GTW", 0.6)
    assert llm_client._reserved_budget(user_id + 1, "GTW") == 0.0

    # Success-path reservation must be released even if ledger recording raises.
    class FakeResponse:
        status_code = 200
        headers = {}
        text = ""

        def json(self):
            return {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {
                    "prompt_tokens": 2,
                    "completion_tokens": 1,
                    "total_tokens": 3,
                },
            }

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return FakeResponse()

    session = get_session_factory()()
    try:
        from hsi_platform.models import User

        user = User(
            username="budget-release",
            display_name="Budget",
            password_hash="x",
            role="researcher",
            is_active=True,
        )
        session.add(user)
        session.commit()
        upsert_config(
            session,
            user.id,
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key": "sk-release-secret",
                "monthly_budget": 10.0,
            },
        )
        monkeypatch.setattr(llm_client.httpx, "Client", FakeClient)

        def broken_record(*args, **kwargs):
            raise RuntimeError("ledger write failed")

        monkeypatch.setattr(llm_client, "_record_usage", broken_record)
        with pytest.raises(RuntimeError):
            llm_client.chat_completion(
                session,
                user.id,
                [{"role": "user", "content": "hi"}],
                operation="test:release",
            )
        assert llm_client._reserved_budget(user.id, "CNY") == 0.0
    finally:
        session.close()


def test_agent_secret_key_settings_and_dotenv_lookup(isolated_platform, monkeypatch, tmp_path):
    from hsi_platform.config import Settings, get_settings, reset_settings_cache
    from hsi_platform.services.agent import llm_config

    assert "agent_secret_key" in Settings.model_fields
    monkeypatch.delenv("HISPLATFORM_AGENT_SECRET_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("HISPLATFORM_AGENT_SECRET_KEY=dotenv-secret\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HISPLATFORM_ROOT_DIR", str(isolated_platform))
    monkeypatch.setenv(
        "HISPLATFORM_DATABASE_URL", f"sqlite:///{isolated_platform / 'var' / 'test.db'}"
    )
    reset_settings_cache()
    try:
        settings = get_settings()
        assert settings.agent_secret_key == "dotenv-secret"
        expected = base64.urlsafe_b64encode(
            hashlib.sha256(b"dotenv-secret").digest()
        )
        assert llm_config._key_from_env() == expected

        # Direct environment variable wins over .env.
        monkeypatch.setenv("HISPLATFORM_AGENT_SECRET_KEY", "env-secret")
        expected_env = base64.urlsafe_b64encode(
            hashlib.sha256(b"env-secret").digest()
        )
        assert llm_config._key_from_env() == expected_env
    finally:
        reset_settings_cache()


def test_password_and_mfa_changes_revoke_other_sessions(isolated_platform, monkeypatch):
    def use_session(client, token):
        client.cookies.clear()
        client.cookies.set("hsi_session", token, domain="testserver.local", path="/")

    app = _auth_client(isolated_platform, monkeypatch)
    with TestClient(app) as client:
        _setup_admin(client)
        first_session = client.cookies.get("hsi_session")
        assert first_session
        _login(client)  # second session for same user
        second_session = client.cookies.get("hsi_session")
        assert second_session and second_session != first_session

        changed = client.patch(
            "/api/auth/me",
            json={
                "current_password": PASSWORD,
                "new_password": "NewStrongPass123!",
            },
        )
        assert changed.status_code == 200, changed.text
        assert client.get("/api/auth/me").status_code == 200

        # The other session (first_session) is invalidated; current one stays.
        use_session(client, first_session)
        assert client.get("/api/auth/me").status_code == 401
        use_session(client, second_session)
        assert client.get("/api/auth/me").status_code == 200

        from hsi_platform.services.mfa import totp_code

        _logout(client)
        _login(client, password="NewStrongPass123!")
        mfa_session = client.cookies.get("hsi_session")
        setup = client.post("/api/auth/mfa/setup")
        assert setup.status_code == 200, setup.text
        secret = setup.json()["secret"]
        # Create a second concurrent session before enabling MFA.
        _login(client, password="NewStrongPass123!")
        other_session = client.cookies.get("hsi_session")
        assert other_session != mfa_session
        use_session(client, mfa_session)
        enabled = client.post(
            "/api/auth/mfa/enable",
            json={"code": totp_code(secret, time.time())},
        )
        assert enabled.status_code == 200, enabled.text
        use_session(client, other_session)
        assert client.get("/api/auth/me").status_code == 401
        use_session(client, mfa_session)
        assert client.get("/api/auth/me").status_code == 200


# --------------------------------------------------------------------------- C5/C6/C7


def test_readiness_liveness_and_detailed_health_status(isolated_platform, monkeypatch):
    from hsi_platform import main as main_module
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        for path in ("/api/health/live", "/livez"):
            response = client.get(path)
            assert response.status_code == 200, path
            payload = response.json()
            assert payload["ok"] is True
            assert payload["status"] == "alive"

        for path in ("/api/health/ready", "/readyz"):
            response = client.get(path)
            assert response.status_code == 200, path
            payload = response.json()
            assert payload["ok"] is True
            assert payload["status"] == "ready"
            assert payload["checks"]["database"]["ok"] is True
            assert payload["checks"]["object_store"]["ok"] is True

        legacy = client.get("/api/health")
        assert legacy.status_code == 200
        assert legacy.json()["ok"] is True

        detailed = client.get("/api/health/detailed")
        assert detailed.status_code == 200
        assert detailed.json()["status"] in {"ok", "degraded"}

        with monkeypatch.context() as nested:
            def broken_db():
                raise RuntimeError("postgres://user:secret@db/internal")

            nested.setattr(main_module, "get_session_factory", broken_db)
            db_down = client.get("/api/health/ready")
            assert db_down.status_code == 503
            db_payload = db_down.json()
            assert db_payload["ok"] is False
            assert db_payload["status"] == "not_ready"
            assert db_payload["checks"]["database"]["ok"] is False
            assert "secret" not in json.dumps(db_payload)
            assert "postgres://" not in json.dumps(db_payload)
            assert client.get("/api/health/live").status_code == 200
            assert client.get("/api/health").status_code == 200

        with monkeypatch.context() as nested:
            class BrokenStore:
                def health(self):
                    return {"backend": "local", "ready": False, "detail": "secret-path"}

            nested.setattr(main_module, "get_object_store", lambda: BrokenStore())
            store_down = client.get("/readyz")
            assert store_down.status_code == 503
            payload = store_down.json()
            assert payload["checks"]["object_store"]["ok"] is False
            assert "secret-path" not in json.dumps(payload)

        with monkeypatch.context() as nested:
            class RaisingStore:
                def health(self):
                    raise RuntimeError("minio secret-key")

            nested.setattr(main_module, "get_object_store", lambda: RaisingStore())
            store_error = client.get("/api/health/ready")
            assert store_error.status_code == 503
            assert "secret-key" not in json.dumps(store_error.json())


def test_upload_bucket_covers_import_bundle_and_probe_paths_exempt():
    from hsi_platform.services.rate_limit import (
        SlidingWindowRateLimiter,
        is_upload_path,
        should_limit_path,
    )

    assert is_upload_path("/api/runs/import-bundle") is True
    assert should_limit_path("/api/health/live") is False
    assert should_limit_path("/api/health/ready") is False
    settings = SimpleNamespace(
        rate_limit_enabled=True,
        api_rate_limit_per_minute=100,
        heavy_rate_limit_per_minute=100,
        upload_rate_limit_per_minute=1,
    )
    limiter = SlidingWindowRateLimiter(window_seconds=60)
    first = limiter.check_and_consume(
        "ip:1.2.3.4", "POST", "/api/runs/import-bundle", settings, now=1000.0
    )
    second = limiter.check_and_consume(
        "ip:1.2.3.4", "POST", "/api/runs/import-bundle", settings, now=1001.0
    )
    assert first.allowed is True
    assert second.allowed is False
    assert second.bucket == "upload"


def test_systemd_templates_install_permissions_and_release_gate():
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    for name in (
        "hisplatform.service.in",
        "hisplatform-worker.service.in",
        "hisplatform-backup.service.in",
    ):
        text = (repo / "deploy" / "systemd" / name).read_text(encoding="utf-8")
        assert "UMask=0077" in text, name

    install_script = (repo / "deploy" / "install-systemd.sh").read_text(encoding="utf-8")
    assert 'chmod 600 "$ROOT/.env"' in install_script
    assert 'chmod 700 "$dir"' in install_script
    assert 'chmod 600 "$path"' in install_script

    dry_run = subprocess.run(
        [
            "bash",
            str(repo / "deploy" / "install-systemd.sh"),
            "--dry-run",
            "--with-worker",
            "--python",
            sys.executable,
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert dry_run.returncode == 0, dry_run.stderr
    assert "UMask=0077" in dry_run.stdout
    assert "hisplatform-worker.service" in dry_run.stdout

    workflow_text = (repo / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8"
    )
    workflow = yaml.safe_load(workflow_text)
    jobs = workflow["jobs"]
    assert "test" in jobs and "release" in jobs
    assert jobs["release"]["needs"] == "test"
    test_steps = json.dumps(jobs["test"]["steps"])
    assert "pytest" in test_steps
    assert "export_openapi.py --check" in test_steps
