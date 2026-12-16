from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "docs" / "openapi.json"

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
ALL_HTTP_METHODS = HTTP_METHODS | {"options", "head", "trace"}
CRITICAL_ENDPOINTS = {
    "/api/health": {"get"},
    "/api/auth/login": {"post"},
    "/api/runs": {"get", "post"},
    "/api/papers": {"get"},
    "/api/papers/upload": {"post"},
    "/api/system": {"get"},
    "/api/datasets": {"get"},
    "/api/models": {"get"},
    "/api/comparisons": {"get"},
    "/api/knowledge/graph": {"get"},
}


@pytest.fixture()
def runtime_schema(tmp_path, monkeypatch):
    root = tmp_path / "platform"
    root.mkdir()
    adapters = root / "adapters"
    adapters.mkdir()
    var = root / "var"
    var.mkdir()
    monkeypatch.setenv("HISPLATFORM_ROOT_DIR", str(root))
    monkeypatch.setenv("HISPLATFORM_ROOT", str(root))
    monkeypatch.setenv("HISPLATFORM_DATABASE_URL", f"sqlite:///{var / 'test.db'}")
    monkeypatch.setenv("HISPLATFORM_STORAGE_BACKEND", "local")
    monkeypatch.setenv("HISPLATFORM_LOCAL_OBJECTS_DIR", str(var / "objects"))
    monkeypatch.setenv("HISPLATFORM_CACHE_DIR", str(var / "cache"))
    monkeypatch.setenv("HISPLATFORM_WORK_DIR", str(var / "work"))
    monkeypatch.setenv("HISPLATFORM_LOG_DIR", str(var / "logs"))
    monkeypatch.setenv("HISPLATFORM_DATA_DIR", str(root / "data"))
    monkeypatch.setenv("HISPLATFORM_ADAPTERS_DIR", str(adapters))
    monkeypatch.setenv("HISPLATFORM_MODEL_RUNTIME", "host")
    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "1")
    monkeypatch.setenv("HISPLATFORM_DATASET_SOURCE_ROOT", str(root / "source"))
    monkeypatch.setenv("HISPLATFORM_EXTERNAL_REPOS_ROOT", str(root / "repos"))
    monkeypatch.setenv("HISPLATFORM_AGENT_ONLINE_ENRICH", "0")

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.db import reset_database_state
    from hsi_platform.services.object_store import reset_object_store

    reset_settings_cache()
    reset_database_state()
    reset_object_store()
    try:
        from hsi_platform.main import create_app

        app = create_app(start_scheduler=False, start_orca=False)
        yield _normalize_operation_ids(app.openapi())
    finally:
        reset_settings_cache()
        reset_database_state()
        reset_object_store()


def _normalize_operation_ids(schema):
    # FastAPI's unique ID uses list(route.methods)[0] from a set, so routes
    # with GET+HEAD can flip operationId suffixes between processes.
    operations = []
    for path_item in schema.get("paths", {}).values():
        for method, operation in path_item.items():
            if (
                method in ALL_HTTP_METHODS
                and isinstance(operation, dict)
                and operation.get("operationId")
            ):
                operations.append((method, operation))
    counts = Counter(operation["operationId"] for _, operation in operations)
    for method, operation in operations:
        operation_id = operation["operationId"]
        if counts[operation_id] > 1:
            base = re.sub(
                r"_(get|head|post|put|patch|delete|options|trace)$",
                "",
                operation_id,
                flags=re.IGNORECASE,
            )
            operation["operationId"] = f"{base}_{method}"
    return schema


def test_openapi_snapshot_matches_runtime_schema(runtime_schema):
    assert SNAPSHOT_PATH.is_file(), "docs/openapi.json is missing; run python scripts/export_openapi.py"
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    snapshot = _normalize_operation_ids(snapshot)
    assert snapshot == runtime_schema


def test_openapi_critical_endpoints_present(runtime_schema):
    paths = runtime_schema.get("paths", {})
    missing: list[str] = []
    for path, expected_methods in CRITICAL_ENDPOINTS.items():
        methods = {
            method
            for method in paths.get(path, {})
            if method in HTTP_METHODS
        }
        for method in sorted(expected_methods - methods):
            missing.append(f"{method.upper()} {path}")
    assert not missing, f"missing OpenAPI endpoints: {', '.join(missing)}"
