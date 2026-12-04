from __future__ import annotations

import json
from pathlib import Path

import yaml
from fastapi.testclient import TestClient


def _fake_orca_script(tmp_path: Path) -> Path:
    script = tmp_path / "fake_orca.sh"
    script.write_text(
        """#!/usr/bin/env bash
case "$1" in
  --version)
    echo "fake-orca 1.0"; exit 0 ;;
  status)
    echo '{"ok":true,"result":{"runtime":{"reachable":true,"state":"ready","appVersion":"1.0"}}}'; exit 0 ;;
  worktree)
    echo '{"ok":true,"result":{"worktree":{"id":"wt-demo","path":"/tmp/demo","displayName":"demo","branch":"main"}}}'; exit 0 ;;
  agent)
    echo '{"ok":true,"result":{"agents":[{"id":"codex","name":"Codex"},{"id":"claude","name":"Claude"}]}}'; exit 0 ;;
  pair)
    echo '{"ok":true,"result":{"webClientUrl":"http://127.0.0.1:6768/web-index.html#pairing=orca%3A%2F%2Fpair%3Fcode%3DeyJ2IjogMiwgImVuZHBvaW50IjogIndzOi8vMTI3LjAuMC4xOjY3NjgifQ","endpoint":"ws://127.0.0.1:6768","deviceId":"device-1"}}'; exit 0 ;;
  repo|open)
    echo '{"ok":true,"result":{}}'; exit 0 ;;
esac
echo '{"ok":false,"error":{"message":"unsupported"}}'
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_orca_status_web_and_setup(isolated_platform, monkeypatch, tmp_path):
    script = _fake_orca_script(tmp_path)
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_BIN", str(script))
    from hsi_platform.config import reset_settings_cache

    reset_settings_cache()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        status = client.get("/api/agent/orca/status")
        assert status.status_code == 200, status.text
        payload = status.json()
        assert payload["installed"] is True
        assert payload["ready"] is True
        assert [item["id"] for item in payload["agents"]] == ["codex", "claude"]

        web = client.get("/api/agent/orca/web?address=127.0.0.1")
        assert web.status_code == 200, web.text
        body = web.json()
        assert body["url"].startswith("/orca/web-index.html#pairing=")
        assert body["proxied"] is True
        assert body["endpoint"].endswith("/orca/ws")
        # The raw loopback URL embeds the same one-time token; never expose it.
        assert "direct_url" not in body

        setup = client.post("/api/agent/orca/setup")
        assert setup.status_code == 200
        assert setup.json()["already_registered"] is True

        start = client.post("/api/agent/orca/start")
        assert start.status_code == 200
        assert start.json()["ok"] is True


def test_agent_health_endpoint(isolated_platform):
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        health = client.get("/api/agent/health")
        assert health.status_code == 200
        payload = health.json()
        assert "score" in payload
        assert "overview" in payload
        assert "issues" in payload


def test_dataset_bridge_for_unsupported_adapter(isolated_platform, synthetic_dataset):
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        files = [
            ("files", (path.name, path.read_bytes(), "application/octet-stream"))
            for path in sorted(synthetic_dataset.iterdir())
        ]
        response = client.post(
            "/api/datasets/upload",
            data={"name": "Toy"},
            files=files,
        )
        assert response.status_code == 200, response.text
        dataset = response.json()

        repo = isolated_platform / "repos" / "agent-test"
        repo.mkdir(parents=True)
        (repo / "train.py").write_text(
            "import argparse\nparser = argparse.ArgumentParser()\n"
            "parser.add_argument('--dataset')\nprint('OA: 90')\n",
            encoding="utf-8",
        )
        adapter = {
            "slug": "agent-test",
            "name": "Agent Test",
            "family": "Test",
            "entry": "train.py",
            "source_path": str(repo),
            "supported_datasets": ["Other"],
            "dataset_flag": "--dataset",
        }
        (isolated_platform / "adapters" / "agent-test.yaml").write_text(
            yaml.safe_dump(adapter), encoding="utf-8"
        )
        models = client.post("/api/models/sync").json()["models"]
        model = next(item for item in models if item["slug"] == "agent-test")

        response = client.post(
            "/api/agent/adapt/dataset",
            json={"target_id": dataset["id"], "model_id": model["id"]},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["result"]["bridged"] == 1
        manifest = payload["result"]["results"][0]["manifest"]
        assert manifest["alias"] == "Toy"
        bridge_dir = Path(manifest["directory"])
        assert (bridge_dir / manifest["files"]["mat"]).is_file()
        assert (bridge_dir / manifest["files"]["gt_mat"]).is_file()
        manifest_path = (
            isolated_platform / "var" / "cache" / "agent" / "bridges" / "agent-test__toy.json"
        )
        assert manifest_path.is_file()
        stored = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert stored["alias"] == "Toy"
