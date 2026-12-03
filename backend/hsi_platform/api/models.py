from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ModelRegistry
from ..services.adapters import doctor, load_adapter
from ..services.model_registry import sync_all_models
from .serializers import model_summary

router = APIRouter(prefix="/api", tags=["models"])


@router.get("/models")
def list_models(session: Session = Depends(get_db)):
    records = session.scalars(select(ModelRegistry).order_by(ModelRegistry.family, ModelRegistry.name)).all()
    return [model_summary(session, record) for record in records]


@router.post("/models/sync")
def sync_models(session: Session = Depends(get_db)):
    sync_all_models(session)
    records = session.scalars(select(ModelRegistry).order_by(ModelRegistry.family, ModelRegistry.name)).all()
    return {"models": [model_summary(session, record) for record in records]}


@router.get("/models/{model_id}")
def get_model(model_id: int, session: Session = Depends(get_db)):
    record = session.get(ModelRegistry, model_id)
    if record is None:
        raise HTTPException(404, "Model not found")
    return model_summary(session, record)


@router.post("/models/{model_id}/doctor")
def run_doctor(model_id: int, session: Session = Depends(get_db)):
    record = session.get(ModelRegistry, model_id)
    if record is None:
        raise HTTPException(404, "Model not found")
    if record.source_type == "native":
        return {"ok": True, "status": "ready", "checks": [{"name": "native", "ok": True, "detail": "built-in"}]}
    spec = None
    if record.adapter_file:
        for item in _load_siblings(Path(record.adapter_file).parent):
            if item.slug == record.slug:
                spec = item
                break
    if spec is None:
        spec = load_adapter(record.slug)
    if spec is None:
        record.status = "unavailable"
        record.status_detail = "Adapter configuration not found"
        session.commit()
        return {"ok": False, "status": "unavailable", "checks": []}
    result = doctor(spec)
    record.status = result["status"]
    record.status_detail = "\n".join(
        f"{check['name']}: {'ok' if check['ok'] else 'failed'} {check.get('detail', '')}"
        for check in result["checks"]
    )
    session.commit()
    return result


def _load_siblings(directory: Path):
    from ..services.adapters import load_adapter_files

    return load_adapter_files(directory)
