"""Benchmark matrix / leaderboard aggregation and export helpers.

Aggregates completed training runs into a ``(model, dataset)`` matrix.  All
queries are bulk-fetched (runs + metrics) and grouped in Python to avoid N+1
queries when the benchmark spans many runs.
"""

from __future__ import annotations

import csv
import io
import math
import statistics
from collections import defaultdict
from datetime import date, datetime, time, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Dataset, DatasetVersion, ModelRegistry, Run, RunMetric

ALLOWED_METRICS = ("oa", "aa", "kappa")
METRIC_LABELS = {"oa": "OA", "aa": "AA", "kappa": "Kappa"}
_METRIC_INDEX = {"oa": 1, "aa": 2, "kappa": 3}


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        try:
            number = float(str(value).strip())
        except (TypeError, ValueError):
            return None
    if not math.isfinite(number):
        return None
    return number


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _norm_dt(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _coerce_date(value: Any, label: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"{label} 必须是 YYYY-MM-DD 格式") from exc


def _select_run_metrics(
    run: Run, buckets: dict[str, list[tuple[int, float | None, float | None, float | None]]]
) -> tuple[int, float | None, float | None, float | None] | None:
    """Mirror ``Run.metrics`` row selection without returning full detail dict."""
    candidates = buckets.get("test") or []
    if not candidates:
        candidates = buckets.get("val") or []
    if not candidates:
        return None
    target = run.best_epoch if run.best_epoch is not None else candidates[-1][0]
    chosen = next((row for row in candidates if row[0] == target), None)
    if chosen is None:
        chosen = candidates[-1]
    return chosen


def build_benchmark(
    session: Session,
    *,
    model_family: str | None = None,
    source_type: str | None = None,
    dataset_slug: str | None = None,
    stage: str | None = None,
    since: date | str | None = None,
    until: date | str | None = None,
    min_runs: int = 1,
    metric: str = "oa",
    q: str | None = None,
) -> dict[str, Any]:
    """Build the benchmark matrix, ranking and summary for the given filters."""
    metric_key = str(metric or "oa").strip().lower()
    if metric_key not in ALLOWED_METRICS:
        raise ValueError("metric 必须是 oa、aa 或 kappa")
    since_date = _coerce_date(since, "since")
    until_date = _coerce_date(until, "until")
    if since_date and until_date and since_date > until_date:
        raise ValueError("since 不能晚于 until")
    try:
        min_runs_value = max(1, int(min_runs))
    except (TypeError, ValueError) as exc:
        raise ValueError("min_runs 必须是整数") from exc

    model_family_filter = (model_family or "").strip() or None
    source_type_filter = (source_type or "").strip().lower() or None
    dataset_slug_filter = (dataset_slug or "").strip() or None
    stage_filter = (stage or "").strip() or None
    q_filter = (q or "").strip() or None

    filters = {
        "model_family": model_family_filter,
        "source_type": source_type_filter,
        "dataset_slug": dataset_slug_filter,
        "stage": stage_filter,
        "since": since_date.isoformat() if since_date else None,
        "until": until_date.isoformat() if until_date else None,
        "min_runs": min_runs_value,
        "metric": metric_key,
        "q": q_filter,
    }

    stmt = (
        select(Run, ModelRegistry, DatasetVersion, Dataset)
        .join(ModelRegistry, Run.model_id == ModelRegistry.id)
        .join(DatasetVersion, Run.dataset_version_id == DatasetVersion.id)
        .join(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(Run.status == "completed", Run.kind == "train")
    )
    if model_family_filter:
        stmt = stmt.where(ModelRegistry.family == model_family_filter)
    if source_type_filter:
        stmt = stmt.where(ModelRegistry.source_type == source_type_filter)
    if dataset_slug_filter:
        stmt = stmt.where(Dataset.slug == dataset_slug_filter)
    if stage_filter:
        stmt = stmt.where(Run.stage == stage_filter)
    if q_filter:
        pattern = f"%{q_filter}%"
        stmt = stmt.where(
            or_(
                ModelRegistry.name.ilike(pattern),
                ModelRegistry.slug.ilike(pattern),
            )
        )
    if since_date:
        stmt = stmt.where(
            Run.created_at >= datetime.combine(since_date, time.min, tzinfo=timezone.utc)
        )
    if until_date:
        stmt = stmt.where(
            Run.created_at <= datetime.combine(until_date, time.max, tzinfo=timezone.utc)
        )

    rows = session.execute(stmt).all()

    run_ids = [run.id for run, _model, _version, _dataset in rows]
    metric_buckets: dict[
        int, dict[str, list[tuple[int, float | None, float | None, float | None]]]
    ] = defaultdict(lambda: {"test": [], "val": []})
    for start in range(0, len(run_ids), 900):
        chunk = run_ids[start : start + 900]
        metric_stmt = (
            select(
                RunMetric.run_id,
                RunMetric.epoch,
                RunMetric.phase,
                RunMetric.oa,
                RunMetric.aa,
                RunMetric.kappa,
            )
            .where(
                RunMetric.run_id.in_(chunk),
                RunMetric.phase.in_(("test", "val")),
                RunMetric.oa.isnot(None),
            )
            .order_by(RunMetric.run_id, RunMetric.epoch, RunMetric.phase)
        )
        for run_id, epoch, phase, oa, aa, kappa in session.execute(metric_stmt).all():
            bucket = metric_buckets[int(run_id)]
            if phase in bucket:
                bucket[phase].append((int(epoch), oa, aa, kappa))

    groups: dict[tuple[int, int], dict[str, Any]] = {}
    for run, model, _version, dataset in rows:
        buckets = metric_buckets.get(run.id)
        if not buckets:
            continue
        chosen = _select_run_metrics(run, buckets)
        if chosen is None:
            continue
        metric_value = _as_float(chosen[_METRIC_INDEX[metric_key]])
        if metric_value is None:
            continue
        key = (model.id, dataset.id)
        entry = groups.get(key)
        if entry is None:
            entry = groups[key] = {
                "model": model,
                "dataset": dataset,
                "values": [],
                "aa_values": [],
                "kappa_values": [],
                "durations": [],
                "times": [],
                "best": None,
                "best_run_id": None,
            }
        entry["values"].append(metric_value)
        aa_value = _as_float(chosen[2])
        if aa_value is not None:
            entry["aa_values"].append(aa_value)
        kappa_value = _as_float(chosen[3])
        if kappa_value is not None:
            entry["kappa_values"].append(kappa_value)
        duration = _as_float(run.duration_sec)
        if duration is not None:
            entry["durations"].append(duration)
        timestamp = _norm_dt(run.finished_at or run.created_at)
        if timestamp is not None:
            entry["times"].append(timestamp)
        best = entry["best"]
        if (
            best is None
            or metric_value > best
            or (metric_value == best and (entry["best_run_id"] is None or run.id < entry["best_run_id"]))
        ):
            entry["best"] = metric_value
            entry["best_run_id"] = run.id

    model_meta: dict[int, dict[str, Any]] = {}
    dataset_meta: dict[int, dict[str, Any]] = {}
    cells: list[dict[str, Any]] = []
    for (model_id, dataset_id), entry in groups.items():
        values: list[float] = entry["values"]
        count = len(values)
        if count < min_runs_value:
            continue
        model = entry["model"]
        dataset = entry["dataset"]
        mean = sum(values) / count
        std = statistics.stdev(values) if count > 1 else 0.0
        durations: list[float] = entry["durations"]
        times: list[datetime] = entry["times"]
        model_meta.setdefault(
            model_id,
            {
                "id": model.id,
                "slug": model.slug,
                "name": model.name,
                "base_model": model.base_model or model.name,
                "family": model.family,
                "source_type": model.source_type,
                "variant_label": model.variant_label or "",
                "code_availability": model.code_availability,
                "deleted": model.deleted_at is not None,
            },
        )
        dataset_meta.setdefault(
            dataset_id,
            {"id": dataset.id, "slug": dataset.slug, "name": dataset.name},
        )
        cells.append(
            {
                "model_id": model_id,
                "dataset_id": dataset_id,
                "dataset_slug": dataset.slug,
                "runs_count": count,
                "mean": mean,
                "std": std,
                "min": min(values),
                "max": max(values),
                "best": entry["best"],
                "best_run_id": entry["best_run_id"],
                "mean_aa": (
                    sum(entry["aa_values"]) / len(entry["aa_values"])
                    if entry["aa_values"]
                    else None
                ),
                "mean_kappa": (
                    sum(entry["kappa_values"]) / len(entry["kappa_values"])
                    if entry["kappa_values"]
                    else None
                ),
                "avg_duration_sec": (sum(durations) / len(durations)) if durations else None,
                "last_run_at": _iso(max(times)) if times else None,
            }
        )

    cells.sort(
        key=lambda cell: (
            str(cell["dataset_slug"]).lower(),
            cell["dataset_id"],
            str(model_meta[cell["model_id"]]["name"]).lower(),
            cell["model_id"],
        )
    )

    datasets = sorted(
        dataset_meta.values(), key=lambda item: (item["slug"].lower(), item["id"])
    )
    models = [
        {
            "id": item["id"],
            "slug": item["slug"],
            "name": item["name"],
            "base_model": item["base_model"],
            "family": item["family"],
            "source_type": item["source_type"],
            "variant_label": item["variant_label"],
            "code_availability": item["code_availability"],
            "deleted": item["deleted"],
        }
        for item in sorted(
            model_meta.values(), key=lambda item: (item["name"].lower(), item["id"])
        )
    ]

    cells_by_model: dict[int, list[dict[str, Any]]] = defaultdict(list)
    cells_by_dataset: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for cell in cells:
        cells_by_model[cell["model_id"]].append(cell)
        cells_by_dataset[cell["dataset_id"]].append(cell)

    dataset_ranks: dict[int, dict[int, int]] = {}
    for dataset_id, dataset_cells in cells_by_dataset.items():
        ordered = sorted(
            dataset_cells,
            key=lambda cell: (
                -cell["mean"],
                str(model_meta[cell["model_id"]]["name"]).lower(),
                cell["model_id"],
            ),
        )
        dataset_ranks[dataset_id] = {
            cell["model_id"]: index for index, cell in enumerate(ordered, start=1)
        }

    ranking_rows: list[dict[str, Any]] = []
    for model_id, model_cells in cells_by_model.items():
        meta = model_meta[model_id]
        ranks = [
            dataset_ranks[cell["dataset_id"]][model_id]
            for cell in model_cells
            if model_id in dataset_ranks.get(cell["dataset_id"], {})
        ]
        ranking_rows.append(
            {
                "model_id": model_id,
                "slug": meta["slug"],
                "name": meta["name"],
                "family": meta["family"],
                "source_type": meta["source_type"],
                "datasets_count": len(model_cells),
                "runs_count": sum(cell["runs_count"] for cell in model_cells),
                "mean_metric": sum(cell["mean"] for cell in model_cells) / len(model_cells),
                "mean_rank": (sum(ranks) / len(ranks)) if ranks else None,
                "best_metric": max(cell["best"] for cell in model_cells),
            }
        )
    ranking_rows.sort(
        key=lambda item: (
            -item["mean_metric"],
            -item["datasets_count"],
            -item["runs_count"],
            str(item["name"]).lower(),
            item["model_id"],
        )
    )
    ranking = [{"rank": index, **item} for index, item in enumerate(ranking_rows, start=1)]

    summary = {
        "models_count": len(models),
        "datasets_count": len(datasets),
        "runs_count": sum(cell["runs_count"] for cell in cells),
        "cells_count": len(cells),
    }
    return {
        "filters": filters,
        "datasets": datasets,
        "models": models,
        "cells": cells,
        "ranking": ranking,
        "summary": summary,
    }


def _export_rows(result: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
    models = {item["id"]: item for item in result.get("models") or []}
    datasets = {item["id"]: item for item in result.get("datasets") or []}
    rows = [
        (cell, models.get(cell["model_id"], {}), datasets.get(cell["dataset_id"], {}))
        for cell in result.get("cells") or []
    ]
    rows.sort(
        key=lambda row: (
            str(row[2].get("slug") or row[0].get("dataset_slug") or "").lower(),
            row[0]["dataset_id"],
            str(row[1].get("name") or "").lower(),
            row[0]["model_id"],
        )
    )
    return rows


def _fmt2(value: float | None) -> str:
    return f"{value:.2f}" if value is not None else ""


def _model_label(model: dict[str, Any], model_id: int) -> str:
    return str(model.get("name") or model.get("slug") or model_id)


def _dataset_label(dataset: dict[str, Any], cell: dict[str, Any]) -> str:
    return str(dataset.get("name") or dataset.get("slug") or cell.get("dataset_slug") or cell["dataset_id"])


def render_benchmark_csv(result: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "Model",
            "Dataset",
            "Runs",
            "Mean",
            "Std",
            "Min",
            "Max",
            "Best",
            "AA",
            "Kappa",
            "BestRun",
        ]
    )
    for cell, model, dataset in _export_rows(result):
        writer.writerow(
            [
                _model_label(model, cell["model_id"]),
                _dataset_label(dataset, cell),
                cell["runs_count"],
                _fmt2(cell.get("mean")),
                _fmt2(cell.get("std")),
                _fmt2(cell.get("min")),
                _fmt2(cell.get("max")),
                _fmt2(cell.get("best")),
                _fmt2(cell.get("mean_aa")),
                _fmt2(cell.get("mean_kappa")),
                cell["best_run_id"] if cell.get("best_run_id") is not None else "",
            ]
        )
    return "\ufeff" + buffer.getvalue()


def _filter_summary(filters: dict[str, Any]) -> str:
    parts = [f"metric={filters.get('metric') or 'oa'}"]
    for key in ("model_family", "source_type", "dataset_slug", "stage", "since", "until", "q"):
        value = filters.get(key)
        if value not in (None, ""):
            parts.append(f"{key}={value}")
    min_runs = filters.get("min_runs")
    if min_runs not in (None, 1):
        parts.append(f"min_runs={min_runs}")
    return ", ".join(parts)


def _md_escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def render_benchmark_markdown(result: dict[str, Any]) -> str:
    filters = result.get("filters") or {}
    metric = str(filters.get("metric") or "oa")
    label = METRIC_LABELS.get(metric, metric.upper())
    lines = [
        "# Benchmark Results",
        "",
        f"Filters: {_filter_summary(filters)}",
        "",
        f"| Model | Dataset | Runs | {label} (mean ± std) | Min | Max | Best | Mean AA | Mean Kappa | Best Run |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cell, model, dataset in _export_rows(result):
        metric_cell = (
            f"{cell['mean']:.2f} ± {cell['std']:.2f}"
            if cell.get("mean") is not None and cell.get("std") is not None
            else ""
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_escape(_model_label(model, cell["model_id"])),
                    _md_escape(_dataset_label(dataset, cell)),
                    str(cell["runs_count"]),
                    metric_cell,
                    _fmt2(cell.get("min")),
                    _fmt2(cell.get("max")),
                    _fmt2(cell.get("best")),
                    _fmt2(cell.get("mean_aa")),
                    _fmt2(cell.get("mean_kappa")),
                    str(cell["best_run_id"]) if cell.get("best_run_id") is not None else "",
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def _tex_escape(value: Any) -> str:
    return "".join(_LATEX_ESCAPES.get(char, char) for char in str(value))


def render_benchmark_latex(result: dict[str, Any]) -> str:
    filters = result.get("filters") or {}
    metric = str(filters.get("metric") or "oa")
    label = METRIC_LABELS.get(metric, metric.upper())
    caption = f"Benchmark results ({_filter_summary(filters)})"
    lines = [
        r"\begin{table}[htbp]",
        r"\centering",
        f"\\caption{{{_tex_escape(caption)}}}",
        r"\begin{tabular}{llrrrrrr}",
        r"\toprule",
        f"Model & Dataset & Runs & {label} & Mean AA & Mean Kappa & Best & Best Run \\\\",
        r"\midrule",
    ]
    for cell, model, dataset in _export_rows(result):
        metric_cell = (
            f"{cell['mean']:.2f} ± {cell['std']:.2f}"
            if cell.get("mean") is not None and cell.get("std") is not None
            else ""
        )
        lines.append(
            " & ".join(
                [
                    _tex_escape(_model_label(model, cell["model_id"])),
                    _tex_escape(_dataset_label(dataset, cell)),
                    str(cell["runs_count"]),
                    metric_cell,
                    _fmt2(cell.get("mean_aa")),
                    _fmt2(cell.get("mean_kappa")),
                    _fmt2(cell.get("best")),
                    str(cell["best_run_id"]) if cell.get("best_run_id") is not None else "",
                ]
            )
            + r" \\"
        )
    lines.extend([r"\bottomrule", r"\end{tabular}", r"\end{table}"])
    return "\n".join(lines) + "\n"


def render_benchmark_export(result: dict[str, Any], fmt: str) -> str:
    fmt_key = str(fmt or "csv").strip().lower()
    if fmt_key == "csv":
        return render_benchmark_csv(result)
    if fmt_key == "markdown":
        return render_benchmark_markdown(result)
    if fmt_key == "latex":
        return render_benchmark_latex(result)
    raise ValueError("format 必须是 csv、markdown 或 latex")


def benchmark_export_filename(fmt: str, today: date | None = None) -> str:
    fmt_key = str(fmt or "csv").strip().lower()
    extensions = {"csv": "csv", "markdown": "md", "latex": "tex"}
    if fmt_key not in extensions:
        raise ValueError("format 必须是 csv、markdown 或 latex")
    day = today or datetime.now(timezone.utc).date()
    return f"benchmark-{day.strftime('%Y%m%d')}.{extensions[fmt_key]}"
