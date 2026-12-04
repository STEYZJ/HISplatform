from __future__ import annotations

from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, DatasetVersion, ModelAsset, ModelRegistry, Run, RunMetric, RunTag
from ..schemas import ModelAssetPatch
from ..services.auth import require_admin
from .serializers import model_asset_summary

router = APIRouter(prefix="/api", tags=["model-assets"])


def _effective_base_model():
    return func.coalesce(func.nullif(ModelRegistry.base_model, ""), ModelRegistry.name)


def _asset_conditions(
    *,
    model_id: int | None = None,
    base_model: str | None = None,
    dataset_id: int | None = None,
    q: str | None = None,
    stage: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
):
    conditions = []
    if model_id:
        conditions.append(ModelAsset.model_id == model_id)
    if base_model:
        model_ids = select(ModelRegistry.id).where(_effective_base_model() == base_model).correlate(None)
        conditions.append(ModelAsset.model_id.in_(model_ids))
    if dataset_id:
        version_ids = select(DatasetVersion.id).where(DatasetVersion.dataset_id == dataset_id).correlate(None)
        conditions.append(ModelAsset.dataset_version_id.in_(version_ids))
    if q:
        pattern = f"%{q}%"
        model_ids = select(ModelRegistry.id).where(or_(
            ModelRegistry.name.ilike(pattern),
            ModelRegistry.slug.ilike(pattern),
            ModelRegistry.base_model.ilike(pattern),
            ModelRegistry.variant_label.ilike(pattern),
        )).correlate(None)
        dataset_ids = select(Dataset.id).where(or_(
            Dataset.name.ilike(pattern),
            Dataset.slug.ilike(pattern),
        )).correlate(None)
        version_ids = select(DatasetVersion.id).where(
            DatasetVersion.dataset_id.in_(dataset_ids)
        ).correlate(None)
        run_ids = select(Run.id).where(or_(
            Run.stage.ilike(pattern),
            Run.notes.ilike(pattern),
        )).correlate(None)
        tag_runs = select(RunTag.run_id).where(RunTag.tag.ilike(pattern)).correlate(None)
        conditions.append(or_(
            ModelAsset.name.ilike(pattern),
            ModelAsset.notes.ilike(pattern),
            ModelAsset.model_id.in_(model_ids),
            ModelAsset.dataset_version_id.in_(version_ids),
            ModelAsset.run_id.in_(run_ids),
            ModelAsset.run_id.in_(tag_runs),
        ))
    if stage:
        run_ids = select(Run.id).where(Run.stage == stage).correlate(None)
        conditions.append(ModelAsset.run_id.in_(run_ids))
    if date_from:
        conditions.append(ModelAsset.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        conditions.append(ModelAsset.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    return conditions


@router.get("/model-assets")
def list_model_assets(
    model_id: int | None = None,
    base_model: str | None = None,
    dataset_id: int | None = None,
    q: str | None = None,
    stage: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
):
    stmt = select(ModelAsset)
    count_stmt = select(func.count(ModelAsset.id))
    for condition in _asset_conditions(
        model_id=model_id,
        base_model=base_model,
        dataset_id=dataset_id,
        q=q,
        stage=stage,
        date_from=date_from,
        date_to=date_to,
    ):
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = int(session.scalar(count_stmt) or 0)
    assets = session.scalars(
        stmt.order_by(ModelAsset.created_at.desc(), ModelAsset.id.desc()).offset(offset).limit(limit)
    ).all()
    return {"items": [model_asset_summary(session, asset) for asset in assets], "total": total}


@router.get("/model-assets/groups")
def list_model_asset_groups(
    base_model: str | None = None,
    dataset_id: int | None = None,
    q: str | None = None,
    stage: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    session: Session = Depends(get_db),
):
    """One row per base model; code variants and experiment records stay under it."""
    conditions = _asset_conditions(
        base_model=base_model,
        dataset_id=dataset_id,
        q=q,
        stage=stage,
        date_from=date_from,
        date_to=date_to,
    )
    rows = session.execute(
        select(
            ModelRegistry.id,
            ModelRegistry.slug,
            ModelRegistry.name,
            ModelRegistry.family,
            ModelRegistry.base_model,
            ModelRegistry.variant_label,
            ModelRegistry.source_path,
            ModelRegistry.status,
            func.count(ModelAsset.id).label("asset_count"),
            func.max(ModelAsset.created_at).label("latest_created_at"),
        )
        .join(ModelAsset, ModelAsset.model_id == ModelRegistry.id)
        .where(*conditions)
        .group_by(ModelRegistry.id)
        .order_by(ModelRegistry.id)
    ).all()

    grouped: dict[str, dict] = {}
    for row in rows:
        base_name = (row.base_model or "").strip() or row.name
        group = grouped.get(base_name)
        if group is None:
            group = {
                "base_model": base_name,
                "family": row.family,
                "variants": [],
                "asset_count": 0,
                "latest_created_at": None,
            }
            grouped[base_name] = group
        group["variants"].append({
            "id": row.id,
            "slug": row.slug,
            "name": row.name,
            "variant_label": row.variant_label or "",
            "source_path": row.source_path,
            "status": row.status,
            "asset_count": int(row.asset_count),
        })
        group["asset_count"] += int(row.asset_count)
        if row.latest_created_at and (
            group["latest_created_at"] is None or row.latest_created_at > group["latest_created_at"]
        ):
            group["latest_created_at"] = row.latest_created_at

    items = []
    for group in grouped.values():
        variants = sorted(group["variants"], key=lambda item: item["id"])
        model_ids = [item["id"] for item in variants]
        datasets = session.execute(
            select(Dataset.id, Dataset.slug, Dataset.name)
            .join(DatasetVersion, DatasetVersion.dataset_id == Dataset.id)
            .join(ModelAsset, ModelAsset.dataset_version_id == DatasetVersion.id)
            .where(ModelAsset.model_id.in_(model_ids), *conditions)
            .distinct()
            .order_by(Dataset.name)
        ).all()
        seed_count = int(session.scalar(
            select(func.count(func.distinct(Run.seed)))
            .join(ModelAsset, ModelAsset.run_id == Run.id)
            .where(ModelAsset.model_id.in_(model_ids), *conditions)
        ) or 0)
        best_oa = session.scalar(
            select(func.max(RunMetric.oa))
            .join(Run, Run.id == RunMetric.run_id)
            .join(ModelAsset, ModelAsset.run_id == Run.id)
            .where(ModelAsset.model_id.in_(model_ids), RunMetric.phase == "test", *conditions)
        )
        representative = variants[0]
        items.append({
            "model": {
                "id": representative["id"],
                "slug": representative["slug"],
                "name": group["base_model"],
                "base_model": group["base_model"],
                "family": group["family"],
            },
            "base_model": group["base_model"],
            "variants": variants,
            "asset_count": group["asset_count"],
            "dataset_count": len(datasets),
            "seed_count": seed_count,
            "datasets": [
                {"id": item.id, "slug": item.slug, "name": item.name}
                for item in datasets
            ],
            "best_oa": best_oa,
            "latest_created_at": group["latest_created_at"].isoformat() if group["latest_created_at"] else None,
        })
    items.sort(key=lambda item: (-item["asset_count"], item["base_model"]))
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
def delete_model_asset(
    asset_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    asset = session.get(ModelAsset, asset_id)
    if asset is None:
        raise HTTPException(404, "Model asset not found")
    session.delete(asset)
    session.commit()
    return {"ok": True}
