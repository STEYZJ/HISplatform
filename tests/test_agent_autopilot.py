from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _fake_zcode(tmp_path: Path) -> Path:
    script = tmp_path / "fake_zcode.sh"
    script.write_text(
        """#!/usr/bin/env bash
printf '%s' '{"status":"succeeded","summary":"fake zcode","changed":{"authors":"Fake Agent"}}' > "$HISPLATFORM_AGENT_TASK_DIR/result.json"
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _enable_agent_mode():
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.app_settings import update_app_settings

    session = get_session_factory()()
    try:
        update_app_settings(
            session,
            {
                "autopilot.enabled": True,
                "autopilot.literature_upload": "agent",
                "autopilot.zcode_mode": "yolo",
            },
        )
    finally:
        session.close()


def test_settings_api_persists(isolated_platform):
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        response = client.patch(
            "/api/settings",
            json={"autopilot.literature_upload": "off", "orca.autostart": False},
        )
        assert response.status_code == 200, response.text
        values = response.json()["values"]
        assert values["autopilot.literature_upload"] == "off"
        assert values["orca.autostart"] is False
        assert client.patch("/api/settings", json={"bad.key": 1}).status_code == 422


def test_upload_enqueues_zcode_task_and_worker_runs(isolated_platform, monkeypatch, tmp_path):
    script = _fake_zcode(tmp_path)
    monkeypatch.setenv("HISPLATFORM_AGENT_ZCODE_BIN", str(script))
    from hsi_platform.config import reset_settings_cache

    reset_settings_cache()
    _enable_agent_mode()

    from hsi_platform.main import create_app
    from hsi_platform.services.agent.task_queue import get_agent_task_worker

    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload",
            data={"title": "Agent Autopilot", "status": "unread"},
            files={"file": ("agent.pdf", PDF, "application/pdf")},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["autopilot"] == "agent"
        assert payload["task_id"]

        assert get_agent_task_worker().run_next_blocking() is True
        tasks = client.get("/api/agent/tasks").json()["items"]
        task = next(item for item in tasks if item["id"] == payload["task_id"])
        assert task["status"] == "succeeded", task
        assert task["result"]["summary"] == "fake zcode"

        retry = client.post(f"/api/agent/tasks/{task['id']}/retry")
        assert retry.status_code == 200
        assert get_agent_task_worker().run_next_blocking() is True
