#!/usr/bin/env python
"""Export or verify the backend OpenAPI contract snapshot.

Usage:
    python scripts/export_openapi.py
    python scripts/export_openapi.py --check
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
for entry in (ROOT, BACKEND_DIR):
    resolved = str(entry)
    if resolved not in sys.path:
        sys.path.insert(0, resolved)

SNAPSHOT_PATH = ROOT / "docs" / "openapi.json"
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def normalize_operation_ids(schema: dict[str, Any]) -> dict[str, Any]:
    """Make duplicate operation IDs deterministic.

    FastAPI derives a route's unique ID from ``list(route.methods)[0]``; since
    ``route.methods`` is a set, a route registered with multiple methods (for
    example GET and HEAD) can alternate between ``_get`` and ``_head`` across
    processes. Normalize such duplicates to ``<base>_<method>`` so the snapshot
    is stable on every run.
    """
    operations: list[tuple[str, dict[str, Any]]] = []
    for path_item in schema.get("paths", {}).values():
        for method, operation in path_item.items():
            if method in HTTP_METHODS and isinstance(operation, dict) and operation.get("operationId"):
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


def _configure_ephemeral_root() -> tuple[str | None, dict[str, str | None]]:
    """Point runtime directories at a temporary root when unset.

    Importing the application creates ``var/`` and ``data/`` directories via
    settings; keep snapshot checks side-effect free unless the caller has
    explicitly configured a root directory.
    """
    names = (
        "HISPLATFORM_ROOT_DIR",
        "HISPLATFORM_DATABASE_URL",
        "HISPLATFORM_LOCAL_OBJECTS_DIR",
        "HISPLATFORM_CACHE_DIR",
        "HISPLATFORM_WORK_DIR",
        "HISPLATFORM_LOG_DIR",
        "HISPLATFORM_DATA_DIR",
    )
    previous = {name: os.environ.get(name) for name in names}
    if previous["HISPLATFORM_ROOT_DIR"]:
        return None, previous
    root = tempfile.mkdtemp(prefix="hsi-openapi-")
    os.environ.setdefault("HISPLATFORM_ROOT_DIR", root)
    os.environ.setdefault(
        "HISPLATFORM_DATABASE_URL", f"sqlite:///{Path(root) / 'var' / 'hsi.db'}"
    )
    os.environ.setdefault(
        "HISPLATFORM_LOCAL_OBJECTS_DIR", str(Path(root) / "var" / "objects")
    )
    os.environ.setdefault("HISPLATFORM_CACHE_DIR", str(Path(root) / "var" / "cache"))
    os.environ.setdefault("HISPLATFORM_WORK_DIR", str(Path(root) / "var" / "work"))
    os.environ.setdefault("HISPLATFORM_LOG_DIR", str(Path(root) / "var" / "logs"))
    os.environ.setdefault("HISPLATFORM_DATA_DIR", str(Path(root) / "data"))
    return root, previous


def _restore_environment(previous: dict[str, str | None]) -> None:
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def build_schema() -> dict[str, Any]:
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    return normalize_operation_ids(app.openapi())


def render_schema(schema: dict[str, Any]) -> str:
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or check the OpenAPI contract snapshot.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit with status 1 if docs/openapi.json differs from the current schema",
    )
    args = parser.parse_args(argv)

    temp_root, previous_env = _configure_ephemeral_root()
    try:
        schema = build_schema()
        rendered = render_schema(schema)
        relative = SNAPSHOT_PATH.relative_to(ROOT)

        if args.check:
            if not SNAPSHOT_PATH.is_file():
                print(
                    f"missing snapshot: {relative}; run python scripts/export_openapi.py",
                    file=sys.stderr,
                )
                return 1
            existing = SNAPSHOT_PATH.read_text(encoding="utf-8")
            if existing != rendered:
                print(
                    f"out of date: {relative}; run python scripts/export_openapi.py",
                    file=sys.stderr,
                )
                return 1
            paths = len(schema.get("paths", {}))
            print(f"OpenAPI snapshot is up to date: {relative} ({paths} paths)")
            return 0

        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(rendered, encoding="utf-8")
        paths = len(schema.get("paths", {}))
        print(f"Wrote {relative} ({paths} paths, {len(rendered.encode('utf-8'))} bytes)")
        return 0
    finally:
        if temp_root is not None:
            shutil.rmtree(temp_root, ignore_errors=True)
        _restore_environment(previous_env)


if __name__ == "__main__":
    raise SystemExit(main())
