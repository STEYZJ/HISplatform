#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from hsi_platform.config import get_settings
from hsi_platform.db import get_session_factory, init_db
from hsi_platform.services.dataset_ingest import discover_dataset_dirs, ingest_all, ingest_dataset_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest local HSI datasets into the platform object store")
    parser.add_argument("--source", default=None, help="Dataset root (defaults to HISPLATFORM_DATASET_SOURCE_ROOT)")
    parser.add_argument("--only", nargs="*", default=None, help="Only ingest these directory names")
    parser.add_argument("--force", action="store_true", help="Create a new version even if the dataset exists")
    args = parser.parse_args(argv)

    settings = get_settings()
    source = Path(args.source or settings.dataset_source_root)
    if not source.is_dir():
        print(f"source root not found: {source}", file=sys.stderr)
        return 2
    init_db()
    session = get_session_factory()()
    try:
        if args.only:
            results = []
            for name in args.only:
                directory = source / name
                try:
                    version = ingest_dataset_dir(session, directory)
                    session.commit()
                    results.append(
                        {
                            "dataset": name,
                            "status": "ok",
                            "version": version.version,
                            "shape": version.shape,
                            "classes": version.classes,
                        }
                    )
                    print(f"[ok] {name}: shape={version.shape} classes={version.classes}")
                except Exception as exc:
                    session.rollback()
                    results.append({"dataset": name, "status": "error", "reason": str(exc)})
                    print(f"[error] {name}: {exc}", file=sys.stderr)
        else:
            results = ingest_all(session, source, skip_existing=not args.force)
        print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
        return 0 if all(item.get("status") != "error" for item in results) else 1
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
