from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..models import Artifact, Checkpoint, ModelAsset, Run
from .files import cleanup_orphan_files
from .object_store import ObjectStore, get_object_store

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


def delete_run_records(
    session: Session,
    run_ids: list[int],
    store: ObjectStore | None = None,
) -> dict:
    """Delete terminal runs that are not protected by a model asset.

    Blocked or missing ids are reported instead of aborting the whole batch, so
    one protected experiment does not prevent cleaning up the rest.
    """
    store = store or get_object_store()
    deleted: list[int] = []
    blocked_assets: list[dict] = []
    blocked_active: list[int] = []
    missing: list[int] = []

    for run_id in dict.fromkeys(int(item) for item in run_ids):
        run = session.get(Run, run_id)
        if run is None:
            missing.append(run_id)
            continue
        if run.status not in TERMINAL_STATUSES:
            blocked_active.append(run_id)
            continue
        # Re-check terminal status atomically in the DB before destructively
        # deleting records (the no-op UPDATE takes a write lock on the row).
        locked = session.execute(
            update(Run)
            .where(Run.id == run.id, Run.status.in_(tuple(TERMINAL_STATUSES)))
            .values(updated_at=Run.updated_at)
            .execution_options(synchronize_session=False)
        )
        if int(locked.rowcount or 0) != 1:
            blocked_active.append(run_id)
            continue
        asset = session.scalar(select(ModelAsset).where(ModelAsset.run_id == run.id))
        if asset is not None:
            blocked_assets.append(
                {"run_id": run.id, "asset_id": asset.id, "asset_name": asset.name}
            )
            continue

        file_ids: list[int] = []
        for artifact in session.scalars(select(Artifact).where(Artifact.run_id == run.id)).all():
            file_ids.append(artifact.file_id)
            try:
                store.delete(artifact.file.object_key)
            except Exception:
                pass
        for checkpoint in session.scalars(select(Checkpoint).where(Checkpoint.run_id == run.id)).all():
            file_ids.append(checkpoint.file_id)
            try:
                store.delete(checkpoint.file.object_key)
            except Exception:
                pass
        session.delete(run)
        session.flush()
        if file_ids:
            cleanup_orphan_files(session, list(dict.fromkeys(file_ids)))
        deleted.append(run_id)

    if deleted:
        session.commit()
    else:
        session.rollback()
    return {
        "deleted": deleted,
        "blocked_assets": blocked_assets,
        "blocked_active": blocked_active,
        "missing": missing,
    }
