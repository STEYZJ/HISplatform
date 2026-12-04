from __future__ import annotations

import json
import time
from pathlib import Path


def _fake_orca(tmp_path: Path) -> Path:
    script = tmp_path / "fake_orca.sh"
    script.write_text(
        """#!/usr/bin/env bash
case "$1" in
  --version) echo "fake-orca 1.0" ;;
  status)
    echo '{"ok":true,"result":{"runtime":{"reachable":false,"state":"not_running","appVersion":"1.0"},"app":{"running":false}}}' ;;
  worktree)
    echo '{"ok":true,"result":{"worktree":{"id":"wt","path":"/tmp/demo","displayName":"demo"}}}' ;;
  agent)
    echo '{"ok":true,"result":{"agents":[{"id":"codex","name":"Codex"}]}}' ;;
  serve)
    echo '{"type":"orca_server_ready","schemaVersion":1,"runtimeId":"fake-runtime","boundEndpoint":"ws://127.0.0.1:6799","health":{"buildVersion":"1.0"},"pairing":{"url":"orca://pair?code=SECRET"}}'
    sleep 60 ;;
  *) echo '{"ok":false}' ;;
esac
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_owned_orca_start_and_stop(isolated_platform, monkeypatch, tmp_path):
    script = _fake_orca(tmp_path)
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_BIN", str(script))
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_MODE", "own")
    monkeypatch.setenv("HISPLATFORM_AGENT_ORCA_START_TIMEOUT", "10")
    from hsi_platform.config import reset_settings_cache

    reset_settings_cache()
    from hsi_platform.services.agent.orca_runtime import OrcaRuntimeManager

    manager = OrcaRuntimeManager()
    manager.start()
    deadline = time.time() + 8
    while time.time() < deadline and manager.snapshot()["phase"] != "ready":
        time.sleep(0.1)
    snapshot = manager.snapshot()
    assert snapshot["phase"] == "ready", snapshot
    assert snapshot["owned"] is True
    assert snapshot["endpoint"] == "ws://127.0.0.1:6799"
    state_path = isolated_platform / "var" / "work" / "agent" / "orca-runtime.json"
    assert state_path.is_file()
    text = state_path.read_text(encoding="utf-8")
    assert "SECRET" not in text
    result = manager.stop()
    assert result["stopped"] is True
    assert not state_path.exists()
