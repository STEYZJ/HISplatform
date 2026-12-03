#!/usr/bin/env python3
"""Import historical experiment results into the platform database/object store.

Examples:
    python scripts/import_history.py --dry-run
    python scripts/import_history.py --apply --limit 20
    python scripts/import_history.py --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from hsi_platform.config import PROJECT_ROOT  # noqa: E402
from hsi_platform.db import get_session_factory, init_db  # noqa: E402
from hsi_platform.services.history_import import (  # noqa: E402
    DEFAULT_ROOTS,
    ImportOptions,
    import_records,
    scan_history,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=Path, help="result root (repeatable)")
    parser.add_argument("--apply", action="store_true", help="write runs and copy artifacts")
    parser.add_argument("--dry-run", action="store_true", help="scan only (default)")
    parser.add_argument("--limit", type=int, default=None, help="stop after N runs")
    parser.add_argument("--no-metrics", action="store_true", help="skip metrics.json-only runs")
    parser.add_argument("--no-artifacts", action="store_true", help="do not copy result files")
    parser.add_argument("--report", type=Path, help="write scan report JSON")
    args = parser.parse_args()

    roots = [path.resolve() for path in (args.root or DEFAULT_ROOTS)]
    options = ImportOptions(
        roots=roots,
        include_metrics=not args.no_metrics,
        copy_artifacts=not args.no_artifacts,
        limit=args.limit,
        apply=not args.dry_run and args.apply,
    )

    init_db()
    session = get_session_factory()()
    try:
        records, skipped = scan_history(options, session)
        by_model = Counter(record.model_slug for record in records)
        by_dataset = Counter(record.dataset_name for record in records)
        by_root: Counter[str] = Counter()
        for record in records:
            for root in roots:
                try:
                    record.source_file.relative_to(root)
                    by_root[str(root.relative_to(PROJECT_ROOT.parent))] += 1
                    break
                except ValueError:
                    continue
        est_bytes = sum(
            path.stat().st_size
            for record in records
            for path, _, _ in record.files
            if path.is_file()
        )
        report = {
            "roots": [str(root.relative_to(PROJECT_ROOT.parent)) for root in roots],
            "found": len(records),
            "skipped": skipped,
            "estimated_artifact_bytes": est_bytes,
            "by_model": dict(by_model.most_common()),
            "by_dataset": dict(by_dataset.most_common()),
            "by_root": dict(by_root),
            "apply": options.apply,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.report:
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        if options.apply:
            result = import_records(records, session, apply=True)
            print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        session.close()


if __name__ == "__main__":
    main()
