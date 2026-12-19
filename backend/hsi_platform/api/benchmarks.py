from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..services.benchmarks import (
    benchmark_export_filename,
    build_benchmark,
    render_benchmark_export,
)

router = APIRouter(prefix="/api", tags=["benchmarks"])

MEDIA_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "latex": "text/x-tex; charset=utf-8",
}


def benchmark_filter_params(
    model_family: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    dataset_slug: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    since: date | None = Query(default=None),
    until: date | None = Query(default=None),
    min_runs: int = Query(default=1, ge=1),
    metric: str = Query(default="oa"),
    q: str | None = Query(default=None),
    dataset_version_id: int | None = Query(default=None),
    split_fingerprint: str | None = Query(default=None),
    split_method: str | None = Query(default=None),
    protocol: str | None = Query(default=None),
    val_is_train: bool | None = Query(default=None),
) -> dict:
    return {
        "model_family": model_family,
        "source_type": source_type,
        "dataset_slug": dataset_slug,
        "stage": stage,
        "since": since,
        "until": until,
        "min_runs": min_runs,
        "metric": metric,
        "q": q,
        "dataset_version_id": dataset_version_id,
        "split_fingerprint": split_fingerprint,
        "split_method": split_method,
        "protocol": protocol,
        "val_is_train": val_is_train,
    }


def _build(session: Session, filters: dict) -> dict:
    try:
        return build_benchmark(session, **filters)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/benchmarks")
def get_benchmarks(
    filters: dict = Depends(benchmark_filter_params),
    session: Session = Depends(get_db),
):
    return _build(session, filters)


@router.get("/benchmarks/leaderboard")
def get_benchmark_leaderboard(
    filters: dict = Depends(benchmark_filter_params),
    session: Session = Depends(get_db),
):
    result = _build(session, filters)
    return {
        "filters": result["filters"],
        "ranking": result["ranking"],
        "summary": result["summary"],
    }


@router.get("/benchmarks/export")
def export_benchmarks(
    format: str = Query(default="csv"),
    filters: dict = Depends(benchmark_filter_params),
    session: Session = Depends(get_db),
):
    fmt = (format or "csv").strip().lower()
    if fmt not in MEDIA_TYPES:
        raise HTTPException(400, "format 必须是 csv、markdown 或 latex")
    result = _build(session, filters)
    try:
        content = render_benchmark_export(result, fmt)
        filename = benchmark_export_filename(fmt)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(
        content=content.encode("utf-8"),
        media_type=MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
