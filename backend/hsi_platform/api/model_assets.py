from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, DatasetVersion, ModelAsset, ModelRegistry, Run, RunMetric
from ..schemas import ModelAssetPatch
from .serializers import model_asset_summary

router = APIRouter(prefix="/api", tags=["model-assets"])


@router.get("/model-assets")
def list_model_assets(
    model_id: int | None = None,
    dataset_id: int | None = None,
    q: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
):
    stmt = select(ModelAsset)
    count_stmt = select(func.count(ModelAsset.id))
    conditions = []
    if model_id:
        conditions.append(ModelAsset.model_id == model_id)
    if dataset_id:
        version_ids = session.scalars(
            select(DatasetVersion.id).where(DatasetVersion.dataset_id == dataset_id)
        ).all()
        conditions.append(ModelAsset.dataset_version_id.in_(version_ids or [-1]))
    if q:
        conditions.append(or_(ModelAsset.name.ilike(f"%{q}%"), ModelAsset.notes.ilike(f"%{q}%")))
    for condition in conditions:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = int(session.scalar(count_stmt) or 0)
    assets = session.scalars(
        stmt.order_by(ModelAsset.created_at.desc(), ModelAsset.id.desc()).offset(offset).limit(limit)
    ).all()
    return {"items": [model_asset_summary(session, asset) for asset in assets], "total": total}


@router.get("/model-assets/groups")
def list_model_asset_groups(session: Session = Depends(get_db)):
    """One row per base model; variants (datasets/seeds/params) stay under it."""
    rows = session.execute(
        select(
            ModelRegistry.id,
            ModelRegistry.slug,
            ModelRegistry.name,
            ModelRegistry.family,
            func.count(ModelAsset.id).label("asset_count"),
            func.max(ModelAsset.created_at).label("latest_created_at"),
        )
        .join(ModelAsset, ModelAsset.model_id == ModelRegistry.id)
        .group_by(ModelRegistry.id)
        .order_by(func.count(ModelAsset.id).desc(), ModelRegistry.name)
    ).all()

    items = []
    for row in rows:
        datasets = session.execute(
            select(Dataset.id, Dataset.slug, Dataset.name)
            .join(DatasetVersion, DatasetVersion.dataset_id == Dataset.id)
            .join(ModelAsset, ModelAsset.dataset_version_id == DatasetVersion.id)
            .where(ModelAsset.model_id == row.id)
            .distinct()
            .order_by(Dataset.name)
        ).all()
        seed_count = int(session.scalar(
            select(func.count(func.distinct(Run.seed)))
            .join(ModelAsset, ModelAsset.run_id == Run.id)
            .where(ModelAsset.model_id == row.id)
        ) or 0)
        best_oa = session.scalar(
            select(func.max(RunMetric.oa))
            .join(Run, Run.id == RunMetric.run_id)
            .join(ModelAsset, ModelAsset.run_id == Run.id)
            .where(ModelAsset.model_id == row.id, RunMetric.phase == "test")
        )
        items.append({
            "model": {
                "id": row.id,
                "slug": row.slug,
                "name": row.name,
                "family": row.family,
            },
            "asset_count": int(row.asset_count),
            "dataset_count": len(datasets),
            "seed_count": seed_count,
            "datasets": [
                {"id": item.id, "slug": item.slug, "name": item.name}
                for item in datasets
            ],
            "best_oa": best_oa,
            "latest_created_at": row.latest_created_at.isoformat() if row.latest_created_at else None,
        })
    return {"items": items, "total": len(items)}


@router.get("/model-assets/{asset_id}")
def get_model_asset(asset_id: int, session: Session = Depends(get_db)):
    asset = session.get(ModelAsset, asset_id)
    if asset is None:
        raise HTTPException(404, "Model asset not found")
    return model_asset_summary(session, asset)


@router.patch("/model-assets/{asset_id}")
def patch_model_asset(asset_id: int, payload: ModelAssetPatch, session: Session = Depends(get_db)):
    asset = session.get(ModelAsset, asset_id)
    if asset is None:
        raise HTTPException(404, "Model asset not found")
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(400, "Name cannot be empty")
        asset.name = name
    if payload.notes is not None:
        asset.notes = payload.notes
    session.commit()
    return model_asset_summary(session, asset)


@router.delete("/model-assets/{asset_id}")
def delete_model_asset(asset_id: int, session: Session = Depends(get_db)):
    asset = session.get(ModelAsset, asset_id)
    if asset is None:
        raise HTTPException(404, "Model asset not found")
    session.delete(asset)
    session.commit()
    return {"ok": True}
