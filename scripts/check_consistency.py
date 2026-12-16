#!/usr/bin/env python
"""Inspect SQLite/object-store consistency and apply safe repairs.

Usage:
    python scripts/check_consistency.py [--json] [--fix]

Exit codes:
    0  巡检一致（或 --fix 后不再有缺失/孤儿/未引用/多余表问题）
    1  发现不一致（未指定 --fix，或 --fix 后仍有问题），或对象存储无法可靠列举
    2  参数/环境/数据库错误（包括配置 MinIO 却回退本地存储）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT / "backend", ROOT):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from hsi_platform.config import get_settings  # noqa: E402
from hsi_platform.db import session_scope  # noqa: E402
from hsi_platform.services.maintenance import (  # noqa: E402
    consistency_report,
    repair_missing_unreferenced,
)
from hsi_platform.services.object_store import get_object_store  # noqa: E402


def _sqlite_db_path(database_url: str) -> Path | None:
    if database_url.startswith("sqlite:////"):
        return Path("/" + database_url[len("sqlite:////") :])
    if database_url.startswith("sqlite:///"):
        return Path(database_url[len("sqlite:///") :])
    return None


def _issue_present(report: dict) -> bool:
    orphan_count = report.get("orphan_object_count")
    return (
        not bool(report.get("ok"))
        or bool(report.get("object_store_error"))
        or (orphan_count is not None and int(orphan_count) > 0)
    )


def _print_file_samples(samples: list[dict], indent: str = "    ") -> None:
    for item in samples:
        print(
            f"{indent}- id={item.get('id')} key={item.get('object_key')} "
            f"filename={item.get('filename')} size={item.get('size')}"
        )


def print_report(report: dict, title: str = "巡检结果") -> None:
    print(f"== {title} ==")
    print(f"存储后端: {report.get('storage_backend', 'unknown')}")
    print(f"状态: {'一致' if report.get('ok') else '发现不一致'}")
    print(f"FileRecord 总数: {report.get('file_record_count', 0)}")

    store_error = report.get("object_store_error")
    if store_error:
        print(f"对象存储错误: {store_error}")

    missing_count = report.get("missing_object_count", 0)
    print(f"缺失对象: {missing_count}")
    missing_samples = (report.get("missing_objects") or {}).get("samples") or []
    if missing_samples:
        _print_file_samples(missing_samples)

    orphan_detail = report.get("orphan_objects") or {}
    orphan_count = report.get("orphan_object_count")
    if orphan_count is None:
        error = orphan_detail.get("error") or "不支持列举对象"
        print(f"孤儿对象: 不可用（{error}）")
    else:
        print(f"孤儿对象: {orphan_count}")
        orphan_samples = orphan_detail.get("samples") or []
        for key in orphan_samples:
            print(f"    - {key}")

    unreferenced_count = report.get("unreferenced_file_record_count", 0)
    print(f"未被引用的 FileRecord: {unreferenced_count}")
    unreferenced_samples = (report.get("unreferenced_file_records") or {}).get(
        "samples"
    ) or []
    if unreferenced_samples:
        _print_file_samples(unreferenced_samples)

    unmanaged = report.get("unmanaged_tables") or []
    print(f"不受管理的表: {', '.join(unmanaged) if unmanaged else '无'}")


def _storage_backend_error(settings, store) -> str | None:
    if str(getattr(settings, "storage_backend", "")).strip().lower() != "minio":
        return None
    try:
        health = store.health()
    except Exception as exc:
        return f"无法检查 MinIO 对象存储状态：{exc}"
    backend = str((health or {}).get("backend") or "")
    ready = bool((health or {}).get("ready", True))
    if backend == "local-fallback" or backend != "minio" or not ready:
        return (
            "配置要求 MinIO 后端，但 MinIO 不可用或已回退本地存储；"
            "为避免错误删除 FileRecord，已中止。请先启动 MinIO 或检查配置。"
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="检查 HISplatform 数据库与对象存储的一致性"
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON 结果")
    parser.add_argument(
        "--fix",
        action="store_true",
        help="先 dry-run 打印，再删除“未被引用且对象缺失”的 FileRecord（不删除对象）",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    db_path = _sqlite_db_path(settings.database_url)
    if (
        db_path is not None
        and str(db_path) != ":memory:"
        and not db_path.is_file()
    ):
        print(f"错误：数据库文件不存在：{db_path}", file=sys.stderr)
        return 2

    try:
        store = get_object_store()
    except Exception as exc:
        print(f"错误：无法初始化对象存储：{exc}", file=sys.stderr)
        return 2
    backend_error = _storage_backend_error(settings, store)
    if backend_error:
        print(f"错误：{backend_error}", file=sys.stderr)
        return 2

    dry_run = None
    repair = None
    after = None
    repair_refused = False
    try:
        with session_scope() as session:
            report = consistency_report(session, store)
            if args.fix:
                dry_run = repair_missing_unreferenced(session, store, dry_run=True)
                if dry_run.get("refused"):
                    repair_refused = True
                else:
                    if not args.json:
                        print_report(report, "修复前巡检结果")
                        print()
                        print("== 安全修复预览（dry-run） ==")
                        ids = dry_run.get("candidate_ids") or []
                        print(
                            f"将删除 {dry_run.get('candidate_count', 0)} 条“未被引用且对象缺失”的 "
                            f"FileRecord：{ids if ids else '无'}"
                        )
                        print("说明：不会删除任何对象文件。")
                        sys.stdout.flush()
                    repair = repair_missing_unreferenced(
                        session,
                        store,
                        dry_run=False,
                        allowed_ids=dry_run.get("candidate_ids") or [],
                    )
                    if repair.get("refused"):
                        repair_refused = True
                    after = consistency_report(session, store)
    except Exception as exc:
        print(f"错误：巡检失败：{exc}", file=sys.stderr)
        return 2

    if args.json:
        if args.fix:
            payload = {
                "before": report,
                "dry_run": dry_run,
                "repair": repair,
                "after": after,
            }
        else:
            payload = report
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    elif args.fix and dry_run is not None:
        if dry_run.get("refused"):
            print_report(report, "巡检结果")
            print()
            print(f"安全修复已拒绝：{dry_run.get('reason')}")
        elif repair is not None:
            print()
            print("== 安全修复执行 ==")
            if repair.get("refused"):
                print(f"安全修复已拒绝：{repair.get('reason')}")
            else:
                deleted_ids = repair.get("deleted_ids") or []
                print(
                    f"已删除 {repair.get('deleted_count', 0)} 条 FileRecord："
                    f"{deleted_ids if deleted_ids else '无'}"
                )
            if after is not None:
                print()
                print_report(after, "修复后巡检结果")
    else:
        print_report(report, "巡检结果")

    if repair_refused:
        return 2
    final_report = after if args.fix and after is not None else report
    if args.fix:
        return 1 if _issue_present(final_report) else 0
    return 1 if _issue_present(report) else 0


if __name__ == "__main__":
    raise SystemExit(main())
