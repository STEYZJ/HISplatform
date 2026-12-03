from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Comparison
from ..schemas import ComparisonCreate
from ..services.comparison import build_comparison, export_comparison
from ..services.records import set_comparison_links
from .serializers import comparison_summary

router = APIRouter(prefix="/api", tags=["comparisons"])


@router.get("/comparisons")
def list_comparisons(session: Session = Depends(get_db)):
    items = session.scalars(select(Comparison).order_by(Comparison.id.desc())).all()
    return [comparison_summary(session, item) for item in items]


@router.post("/comparisons/preview")
def preview_comparison(payload: ComparisonCreate, session: Session = Depends(get_db)):
    return build_comparison(session, payload.run_ids, payload.group_ids, payload.options)


@router.post("/comparisons")
def save_comparison(payload: ComparisonCreate, session: Session = Depends(get_db)):
    comparison = Comparison(name=payload.name, notes=payload.notes)
    session.add(comparison)
    session.flush()
    set_comparison_links(session, comparison, payload.run_ids, payload.group_ids, payload.options)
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
