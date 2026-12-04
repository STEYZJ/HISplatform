from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, DatasetVersion, ModelAsset, ModelRegistry, Paper, Run, RunTag

router = APIRouter(prefix="/api", tags=["search"])


@router.get("/search")
def global_search(
    q: str = Query(min_length=1, max_length=128),
    limit: int = Query(default=5, ge=1, le=10),
    session: Session = Depends(get_db),
):
    pattern = f"%{q.strip()}%"
    tag_runs = select(RunTag.run_id).where(RunTag.tag.ilike(pattern))
    runs = session.scalars(
        select(Run)
        .outerjoin(ModelRegistry, Run.model_id == ModelRegistry.id)
        .outerjoin(DatasetVersion, Run.dataset_version_id == DatasetVersion.id)
        .outerjoin(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(or_(
            Run.name.ilike(pattern),
            Run.stage.ilike(pattern),
            Run.notes.ilike(pattern),
            Run.id.in_(tag_runs),
            ModelRegistry.name.ilike(pattern),
            ModelRegistry.slug.ilike(pattern),
            Dataset.name.ilike(pattern),
            Dataset.slug.ilike(pattern),
        ))
        .order_by(Run.created_at.desc(), Run.id.desc())
        .limit(limit)
    ).all()
    models = session.scalars(
        select(ModelRegistry)
        .where(
            ModelRegistry.deleted_at.is_(None),
            or_(
                ModelRegistry.name.ilike(pattern),
                ModelRegistry.slug.ilike(pattern),
                ModelRegistry.family.ilike(pattern),
            ),
        )
        .order_by(ModelRegistry.name)
        .limit(limit)
    ).all()
    datasets = session.scalars(
        select(Dataset)
        .where(
            Dataset.deleted_at.is_(None),
            or_(Dataset.name.ilike(pattern), Dataset.slug.ilike(pattern)),
        )
        .order_by(Dataset.name)
        .limit(limit)
    ).all()
    assets = session.scalars(
        select(ModelAsset)
        .where(ModelAsset.name.ilike(pattern))
        .order_by(ModelAsset.created_at.desc(), ModelAsset.id.desc())
        .limit(limit)
    ).all()
    papers = session.scalars(
        select(Paper)
        .where(or_(
            Paper.title.ilike(pattern),
            Paper.authors.ilike(pattern),
            Paper.venue.ilike(pattern),
            Paper.notes.ilike(pattern),
        ))
        .order_by(Paper.updated_at.desc(), Paper.id.desc())
        .limit(limit)
    ).all()
    return {
        "q": q.strip(),
        "runs": [
            {
                "id": run.id,
                "name": run.name,
                "status": run.status,
                "model": run.model_record.name if run.model_record else None,
                "dataset": run.dataset_version.dataset.name if run.dataset_version and run.dataset_version.dataset else None,
                "oa": run.metrics.get("oa") if run.metrics else None,
            }
            for run in runs
        ],
        "models": [
            {"id": model.id, "name": model.name, "slug": model.slug, "family": model.family}
            for model in models
        ],
        "datasets": [
            {"id": dataset.id, "name": dataset.name, "slug": dataset.slug}
            for dataset in datasets
        ],
        "assets": [
            {"id": asset.id, "name": asset.name, "run_id": asset.run_id}
            for asset in assets
        ],
        "papers": [
            {
                "id": paper.id,
                "title": paper.title,
                "authors": paper.authors,
                "year": paper.year,
                "status": paper.status,
            }
            for paper in papers
        ],
    }
