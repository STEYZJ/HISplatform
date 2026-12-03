from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Checkpoint, ModelAsset, Run


def create_asset_for_run(session: Session, run: Run) -> ModelAsset | None:
    """Create one immutable model-asset record for a completed training run."""
    if run.kind != "train" or run.status != "completed":
        return None
    existing = session.scalar(select(ModelAsset).where(ModelAsset.run_id == run.id))
    if existing is not None:
        return existing
    best = session.scalar(
        select(Checkpoint)
        .where(Checkpoint.run_id == run.id, Checkpoint.is_best.is_(True))
        .limit(1)
    )
    if best is None:
        best = session.scalar(
            select(Checkpoint).where(Checkpoint.run_id == run.id).order_by(Checkpoint.epoch.desc()).limit(1)
        )
    name = f"{run.name} (#{run.id})"
    asset = ModelAsset(
        name=name,
        run_id=run.id,
        checkpoint_id=best.id if best is not None else None,
        model_id=run.model_id,
        dataset_version_id=run.dataset_version_id,
    )
    session.add(asset)
    session.flush()
    return asset
