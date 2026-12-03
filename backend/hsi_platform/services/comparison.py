from __future__ import annotations

import csv
import io
from pathlib import Path

from sqlalchemy.orm import Session

from ..models import DatasetVersion, Run, RunGroup
from ..utils import flatten_dict
from ..api.serializers import file_url, group_summary, run_metrics_payload, run_summary


def _resolve_runs(session: Session, run_ids: list[int], group_ids: list[int]) -> list[Run]:
    runs: dict[int, Run] = {}
    for rid in run_ids or []:
        run = session.get(Run, int(rid))
        if run is not None:
            runs[run.id] = run
    for gid in group_ids or []:
        group = session.get(RunGroup, int(gid))
        if group is None:
            continue
        for run in group.runs:
            runs[run.id] = run
    return sorted(runs.values(), key=lambda r: r.id)


def build_comparison(
    session: Session,
    run_ids: list[int] | None = None,
    group_ids: list[int] | None = None,
    options: dict | None = None,
) -> dict:
    runs = _resolve_runs(session, run_ids or [], group_ids or [])
    if not runs:
        return {
            "runs": [],
            "series": {},
            "per_class": {"classes": [], "rows": []},
            "config_diff": [],
            "split_fingerprints": [],
            "warnings": ["No runs selected"],
        }
    options = options or {}
    summaries = [run_summary(session, run, detail=True) for run in runs]
    series = {str(run.id): run_metrics_payload(session, run) for run in runs}
    classes: list[int] = []
    class_names: dict[str, str] = {}
    for run in runs:
        version = session.get(DatasetVersion, run.dataset_version_id) if run.dataset_version_id else None
        if version:
            for idx, name in enumerate(version.class_names or []):
                class_names[str(idx)] = name
    for summary in summaries:
        per_class = (summary.get("metrics") or {}).get("per_class_accuracy") or {}
        for key in per_class:
            try:
                value = int(key)
            except ValueError:
                continue
            if value not in classes:
                classes.append(value)
    classes.sort()
    rows = []
    for summary in summaries:
        metrics = summary.get("metrics") or {}
        per_class = metrics.get("per_class_accuracy") or {}
        label = f"#{summary['id']} {summary['model']['name'] if summary.get('model') else ''} seed {summary['seed']}"
        rows.append(
            {
                "run_id": summary["id"],
                "label": label,
                "status": summary["status"],
                "values": {str(c): per_class.get(str(c)) for c in classes},
                "oa": metrics.get("oa"),
                "aa": metrics.get("aa"),
                "kappa": metrics.get("kappa"),
            }
        )

    param_keys: dict[str, dict[int, object]] = {}
    for summary in summaries:
        flat = flatten_dict({"params": summary.get("params") or {}, "model": (summary.get("model") or {}).get("slug")})
        for key, value in flat.items():
            param_keys.setdefault(key, {})[summary["id"]] = value
    config_diff = []
    for key in sorted(param_keys):
        values = param_keys[key]
        distinct = {repr(v) for v in values.values()}
        if len(distinct) > 1:
            config_diff.append(
                {
                    "key": key,
                    "values": {str(rid): values.get(rid) for rid in [s["id"] for s in summaries]},
                    "different": True,
                }
            )

    fingerprints = sorted({run.split_fingerprint for run in runs if run.split_fingerprint})
    warnings = []
    if len(fingerprints) > 1:
        warnings.append("所选实验使用了不同的 split，指标不可直接横向比较。")
    datasets = {
        f"{s['dataset']['slug']} v{s['dataset']['version']}" for s in summaries if s.get("dataset")
    }
    if len(datasets) > 1:
        warnings.append("所选实验使用了不同数据集，横向比较仅作参考。")

    groups = []
    for gid in group_ids or []:
        group = session.get(RunGroup, int(gid))
        if group is not None:
            groups.append(group_summary(session, group, detail=True))

    return {
        "runs": summaries,
        "series": series,
        "per_class": {
            "classes": [{"id": c, "name": class_names.get(str(c), f"Class {c + 1}")} for c in classes],
            "rows": rows,
        },
        "config_diff": config_diff,
        "split_fingerprints": fingerprints,
        "warnings": warnings,
        "groups": groups,
        "options": options,
        "summary_table": [
            {
                "run_id": s["id"],
                "label": (
                    f"#{s['id']} {s['model']['name'] if s.get('model') else ''} "
                    f"{s['dataset']['slug'] if s.get('dataset') else ''} seed {s['seed']}"
                ),
                "model": s["model"]["name"] if s.get("model") else "",
                "dataset": s["dataset"]["slug"] if s.get("dataset") else "",
                "seed": s["seed"],
                "status": s["status"],
                "oa": (s.get("metrics") or {}).get("oa"),
                "aa": (s.get("metrics") or {}).get("aa"),
                "kappa": (s.get("metrics") or {}).get("kappa"),
                "best_epoch": s.get("best_epoch"),
                "duration_sec": s.get("duration_sec"),
                "split_fingerprint": s.get("split_fingerprint"),
                "map_url": next(
                    (a["url"] for a in s.get("artifacts", []) if a["kind"] == "classification_map"),
                    None,
                ),
            }
            for s in summaries
        ],
    }


def export_comparison(payload: dict, fmt: str) -> tuple[bytes, str, str]:
    fmt = (fmt or "json").lower()
    if fmt == "json":
        import json

        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), "application/json", "comparison.json"
    rows = payload.get("summary_table") or []
    if fmt == "csv":
        buffer = io.StringIO()
        fields = ["run_id", "label", "model", "dataset", "seed", "status", "oa", "aa", "kappa", "best_epoch", "duration_sec", "split_fingerprint"]
        writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue().encode("utf-8"), "text/csv", "comparison.csv"
    lines = ["# 实验对比", ""]
    if payload.get("warnings"):
        lines.extend(["## 警告", ""] + [f"- {item}" for item in payload["warnings"]] + [""])
    lines.append("| Run | Model | Dataset | Seed | OA | AA | Kappa | Best epoch |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for row in rows:
        lines.append(
            f"| {row['label']} | {row['model']} | {row['dataset']} | {row['seed']} | "
            f"{_fmt(row['oa'])} | {_fmt(row['aa'])} | {_fmt(row['kappa'])} | {row['best_epoch']} |"
        )
    return "\n".join(lines).encode("utf-8"), "text/markdown", "comparison.md"


def _fmt(value) -> str:
    if value is None:
        return "-"
    return f"{float(value):.2f}"
