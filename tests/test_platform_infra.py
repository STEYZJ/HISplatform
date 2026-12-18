from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def test_api_v1_alias_rewrites_to_api_and_adds_header(isolated_platform):
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        plain = client.get("/api/health")
        assert plain.status_code == 200
        assert "x-api-version" not in plain.headers
        versioned = client.get("/api/v1/health")
        assert versioned.status_code == 200
        assert versioned.headers["x-api-version"] == "v1"
        assert versioned.json()["ok"] is True
        assert versioned.json()["app"] == plain.json()["app"]
        schema = client.get("/api/v1/meta/training-schema")
        assert schema.status_code == 200
        assert "native" in schema.json()


def test_worker_lock_is_exclusive_and_releasable(tmp_path):
    from hsi_platform.services import worker_lock

    lock_file = tmp_path / "worker.lock"
    assert worker_lock.acquire_worker_lock(lock_file) is True
    assert worker_lock.worker_lock_held() is True
    # 同一进程重复获取应失败（保持非重入语义）。
    assert worker_lock.acquire_worker_lock(lock_file) is False
    worker_lock.release_worker_lock()
    assert worker_lock.worker_lock_held() is False
    assert worker_lock.acquire_worker_lock(lock_file) is True
    worker_lock.release_worker_lock()


def test_worker_lock_rejects_second_process(tmp_path):
    import subprocess
    import sys

    from hsi_platform.services import worker_lock

    lock_file = tmp_path / "worker.lock"
    assert worker_lock.acquire_worker_lock(lock_file) is True
    try:
        code = (
            "import sys\n"
            "from pathlib import Path\n"
            "from hsi_platform.services.worker_lock import acquire_worker_lock\n"
            f"sys.exit(0 if acquire_worker_lock(Path({str(lock_file)!r})) is False else 2)\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(Path(__file__).resolve().parents[1]),
        )
        assert result.returncode == 0, result.stderr
    finally:
        worker_lock.release_worker_lock()


def test_worker_module_importable_and_defaults():
    from hsi_platform import worker
    from hsi_platform.config import Settings

    assert callable(worker.run_worker)
    assert Settings.model_fields["model_runtime"].default == "docker"
    assert Settings.model_fields["embedded_scheduler"].default is True
