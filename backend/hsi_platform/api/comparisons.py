from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Comparison, Run, RunGroup
from ..schemas import ComparisonCreate
from ..services.comparison import build_comparison, export_comparison
from ..services.records import set_comparison_links
from .serializers import comparison_summary

router = APIRouter(prefix="/api", tags=["comparisons"])


def _normalize_selection(
    session: Session, payload: ComparisonCreate
) -> tuple[list[int], list[int]]:
    run_ids = list(dict.fromkeys(int(rid) for rid in (payload.run_ids or [])))
    group_ids = list(dict.fromkeys(int(gid) for gid in (payload.group_ids or [])))
    for run_id in run_ids:
        if session.get(Run, run_id) is None:
            raise HTTPException(400, f"Run {run_id} not found")
    for group_id in group_ids:
        if session.get(RunGroup, group_id) is None:
            raise HTTPException(400, f"Run group {group_id} not found")
    if not run_ids and not group_ids:
        raise HTTPException(400, "至少选择一个实验或实验组")
    return run_ids, group_ids


@router.get("/comparisons")
def list_comparisons(session: Session = Depends(get_db)):
    items = session.scalars(select(Comparison).order_by(Comparison.id.desc())).all()
    return [comparison_summary(session, item) for item in items]


@router.post("/comparisons/preview")
def preview_comparison(payload: ComparisonCreate, session: Session = Depends(get_db)):
    run_ids, group_ids = _normalize_selection(session, payload)
    return build_comparison(session, run_ids, group_ids, payload.options)


@router.post("/comparisons")
def save_comparison(payload: ComparisonCreate, session: Session = Depends(get_db)):
    run_ids, group_ids = _normalize_selection(session, payload)
    comparison = Comparison(name=payload.name, notes=payload.notes)
    session.add(comparison)
    session.flush()
    set_comparison_links(session, comparison, run_ids, group_ids, payload.options)
    session.commit()
    return comparison_summary(session, comparison, detail=True)


@router.get("/comparisons/{comparison_id}")
def get_comparison(comparison_id: int, session: Session = Depends(get_db)):
    comparison = session.get(Comparison, comparison_id)
    if comparison is None:
        raise HTTPException(404, "Comparison not found")
    payload = build_comparison(session, comparison.run_ids, comparison.group_ids, comparison.options)
    payload["comparison"] = comparison_summary(session, comparison)
    return payload


@router.get("/comparisons/{comparison_id}/export")
def export_saved_comparison(
    comparison_id: int,
    format: str = Query(default="json", pattern="^(json|csv|markdown|md)$"),
    session: Session = Depends(get_db),
):
    comparison = session.get(Comparison, comparison_id)
    if comparison is None:
        raise HTTPException(404, "Comparison not found")
    payload = build_comparison(session, comparison.run_ids, comparison.group_ids, comparison.options)
    data, media_type, filename = export_comparison(payload, format)
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/comparisons/{comparison_id}")
def delete_comparison(comparison_id: int, session: Session = Depends(get_db)):
    comparison = session.get(Comparison, comparison_id)
    if comparison is None:
        raise HTTPException(404, "Comparison not found")
    session.delete(comparison)
    session.commit()
    return {"ok": True}
