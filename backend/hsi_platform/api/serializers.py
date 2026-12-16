from __future__ import annotations

from datetime import timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Artifact,
    Checkpoint,
    Comparison,
    Dataset,
    DatasetVersion,
    FileRecord,
    ModelRegistry,
    Paper,
    Run,
    RunGroup,
    User,
    RunMetric,
    RunResource,
    Split,
)
from ..services.adapters import normalize_capabilities
from ..services.literature import dataset_literature, model_literature


def audit_event_summary(event) -> dict:
    created_at = event.created_at
    if created_at is not None and created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return {
        "id": event.id,
        "kind": event.kind,
        "actor_id": event.actor_id,
        "actor_username": event.actor_username,
        "actor_role": event.actor_role,
        "method": event.method,
        "path": event.path,
        "status_code": event.status_code,
        "ip_address": event.ip_address,
        "user_agent": event.user_agent,
        "duration_ms": event.duration_ms,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "message": event.message,
        "detail": event.detail,
        "created_at": created_at.isoformat() if created_at else None,
    }


def file_url(file_id: int | None, download: bool = False) -> str | None:
    if not file_id:
        return None
    suffix = "/download" if download else ""
    return f"/api/files/{file_id}{suffix}"


def paper_summary(
    session: Session, paper: Paper, keywords: list[str] | None = None
) -> dict:
    record = session.get(FileRecord, paper.file_id) if paper.file_id else None
    owner = paper.owner
    return {
        "id": paper.id,
        "title": paper.title,
        "authors": paper.authors,
        "venue": paper.venue,
        "year": paper.year,
        "doi": paper.doi,
        "url": paper.url,
        "abstract": paper.abstract,
        "notes": paper.notes,
        "status": paper.status,
        "favorite": paper.favorite,
        "partition": paper.partition,
        "tags": [tag.name for tag in paper.tags],
        "keywords": keywords or [],
        "file_id": paper.file_id,
        "file_url": file_url(paper.file_id),
        "download_url": file_url(paper.file_id, download=True),
        "filename": record.filename if record else "",
        "size": record.size if record else 0,
        "owner": (
            {
                "id": owner.id,
                "username": owner.username,
                "display_name": owner.display_name or owner.username,
            }
            if owner is not None
            else None
        ),
        "created_at": paper.created_at.isoformat() if paper.created_at else None,
        "updated_at": paper.updated_at.isoformat() if paper.updated_at else None,
    }


def split_summary(split: Split) -> dict:
    return {
        "id": split.id,
        "name": split.name,
        "method": split.method,
        "seed": split.seed,
        "config": split.config,
        "train_count": split.train_count,
        "val_count": split.val_count,
        "test_count": split.test_count,
        "fingerprint": split.fingerprint,
        "file_id": split.file_id,
        "file_url": file_url(split.file_id),
        "meta": split.meta,
        "created_at": split.created_at.isoformat() if split.created_at else None,
    }


def dataset_version_summary(session: Session, version: DatasetVersion) -> dict:
    preview_ids = {
        item.role: item.file_id
        for item in version.files
        if item.role in {"preview_rgb", "preview_gt"}
    }
    splits = session.scalars(
        select(Split).where(Split.dataset_version_id == version.id).order_by(Split.id.desc())
    ).all()
    return {
        "id": version.id,
        "dataset_id": version.dataset_id,
        "version": version.version,
        "shape": version.shape,
        "bands": version.bands,
        "classes": version.classes,
        "class_names": version.class_names,
        "class_counts": version.class_counts,
        "labeled_pixels": version.labeled_pixels,
        "dtype": version.dtype,
        "status": version.status,
        "meta": version.meta,
        "preview_rgb_url": file_url(preview_ids.get("preview_rgb")),
        "preview_gt_url": file_url(preview_ids.get("preview_gt")),
        "file_count": len([f for f in version.files if not f.role.startswith("preview_")]),
        "splits": [split_summary(s) for s in splits],
        "created_at": version.created_at.isoformat() if version.created_at else None,
    }


def dataset_summary(session: Session, dataset: Dataset, include_versions: bool = False) -> dict:
    versions = session.scalars(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
    ).all()
    latest = versions[0] if versions else None
    payload = {
        "id": dataset.id,
        "slug": dataset.slug,
        "name": dataset.name,
        "description": dataset.description,
        "source": dataset.source,
        "builtin": dataset.builtin,
        "default_patch_size": dataset.default_patch_size,
        "class_names": dataset.class_names,
        "notes": dataset.notes,
        "literature": dataset_literature(dataset.slug),
        "version_count": len(versions),
        "latest_version": dataset_version_summary(session, latest) if latest else None,
        "created_at": dataset.created_at.isoformat() if dataset.created_at else None,
        "updated_at": dataset.updated_at.isoformat() if dataset.updated_at else None,
        "deleted_at": dataset.deleted_at.isoformat() if dataset.deleted_at else None,
    }
    if include_versions:
        payload["versions"] = [dataset_version_summary(session, v) for v in versions]
    return payload


def model_summary(session: Session, model: ModelRegistry, include_counts: bool = True) -> dict:
    payload = {
        "id": model.id,
        "slug": model.slug,
        "name": model.name,
        "family": model.family,
        "base_model": model.base_model or model.name,
        "variant_label": model.variant_label or "",
        "description": model.description,
        "source_type": model.source_type,
        "code_availability": model.code_availability,
        "source_path": model.source_path,
        "entry": model.entry,
        "python_path": model.python_path,
        "adapter_file": model.adapter_file,
        "supported_datasets": model.supported_datasets,
        "param_schema": model.param_schema,
        "defaults": model.defaults,
        "capabilities": normalize_capabilities(model.capabilities),
        "status": model.status,
        "status_detail": model.status_detail,
        "meta": model.meta,
        "literature": model_literature(model.slug),
        "updated_at": model.updated_at.isoformat() if model.updated_at else None,
        "deleted_at": model.deleted_at.isoformat() if model.deleted_at else None,
    }
    if include_counts:
        payload["run_count"] = int(
            session.scalar(select(func.count(Run.id)).where(Run.model_id == model.id)) or 0
        )
        last = session.scalar(
            select(Run).where(Run.model_id == model.id).order_by(Run.id.desc()).limit(1)
        )
        payload["last_run"] = run_summary(session, last) if last else None
    return payload


def run_metrics_payload(session: Session, run: Run) -> dict:
    rows = session.scalars(
        select(RunMetric).where(RunMetric.run_id == run.id).order_by(RunMetric.epoch, RunMetric.phase)
    ).all()
    series: dict[str, list[dict]] = {}
    for row in rows:
        series.setdefault(row.phase, []).append(
            {
                "epoch": row.epoch,
                "loss": row.loss,
                "oa": row.oa,
                "aa": row.aa,
                "kappa": row.kappa,
                "lr": row.lr,
            }
        )
    return series


def run_summary(session: Session, run: Run, detail: bool = False) -> dict:
    model = session.get(ModelRegistry, run.model_id) if run.model_id else None
    version = (
        session.get(DatasetVersion, run.dataset_version_id) if run.dataset_version_id else None
    )
    dataset = session.get(Dataset, version.dataset_id) if version else None
    split = session.get(Split, run.split_id) if run.split_id else None
    summary = run.summary or {}
    metrics = summary.get("metrics") or {}
    owner = session.get(User, run.owner_id) if run.owner_id else None
    payload = {
        "id": run.id,
        "name": run.name,
        "kind": run.kind,
        "status": run.status,
        "group_id": run.group_id,
        "parent_run_id": run.parent_run_id,
        "seed": run.seed,
        "device": run.device,
        "tmux_session": run.tmux_session,
        "stage": run.stage,
        "tags": run.tags or [],
        "notes": run.notes,
        "params": run.params or {},
        "summary": summary if detail else {
            "metrics": metrics,
            "best_epoch": summary.get("best_epoch"),
            "selection_mode": summary.get("selection_mode"),
            "duration_sec": summary.get("duration_sec"),
        },
        "metrics": metrics,
        "best_epoch": run.best_epoch,
        "split_fingerprint": run.split_fingerprint,
        "error": run.error if detail else (run.error[:500] if run.error else ""),
        "duration_sec": run.duration_sec,
        "owner": {
            "id": owner.id,
            "username": owner.username,
            "display_name": owner.display_name or owner.username,
            "role": owner.role,
        } if owner else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "dataset": {
            "id": dataset.id,
            "slug": dataset.slug,
            "name": dataset.name,
            "version_id": version.id,
            "version": version.version,
            "classes": version.classes,
            "class_names": version.class_names,
            "shape": version.shape,
        }
        if dataset and version
        else None,
        "model": {
            "id": model.id,
            "slug": model.slug,
            "name": model.name,
            "family": model.family,
            "source_type": model.source_type,
            "code_availability": model.code_availability,
            "capabilities": normalize_capabilities(model.capabilities),
        }
        if model
        else None,
        "split": split_summary(split) if split else None,
    }
    if detail:
        resource = session.get(RunResource, run.id)
        payload["resources"] = {
            "gpu_index": resource.gpu_index,
            "gpu_memory_peak_mb": resource.gpu_memory_peak_mb,
            "gpu_memory_avg_mb": resource.gpu_memory_avg_mb,
            "gpu_util_avg": resource.gpu_util_avg,
            "gpu_util_max": resource.gpu_util_max,
            "cpu_peak_percent": resource.cpu_peak_percent,
            "ram_peak_mb": resource.ram_peak_mb,
            "samples": resource.samples,
            "scope": resource.scope,
        } if resource else None
        artifacts = session.scalars(
            select(Artifact).where(Artifact.run_id == run.id).order_by(Artifact.id)
        ).all()
        checkpoints = session.scalars(
            select(Checkpoint).where(Checkpoint.run_id == run.id).order_by(Checkpoint.epoch)
        ).all()
        payload["metrics_series"] = run_metrics_payload(session, run)
        payload["artifacts"] = [
            {
                "id": item.id,
                "kind": item.kind,
                "name": item.name,
                "file_id": item.file_id,
                "url": file_url(item.file_id),
                "download_url": file_url(item.file_id, download=True),
                "meta": item.meta,
            }
            for item in artifacts
        ]
        payload["checkpoints"] = [
            {
                "id": cp.id,
                "epoch": cp.epoch,
                "is_best": cp.is_best,
                "metrics": cp.metrics,
                "file_id": cp.file_id,
                "url": file_url(cp.file_id),
                "download_url": file_url(cp.file_id, download=True),
            }
            for cp in checkpoints
        ]
        payload["log_url"] = next(
            (item["url"] for item in payload["artifacts"] if item["kind"] == "log"), None
        )
        payload["has_map"] = any(item["kind"] == "classification_map" for item in payload["artifacts"])
    return payload


def group_summary(session: Session, group: RunGroup, detail: bool = False) -> dict:
    runs = session.scalars(
        select(Run).where(Run.group_id == group.id).order_by(Run.seed, Run.id)
    ).all()
    completed = [r for r in runs if r.status == "completed" and (r.summary or {}).get("metrics")]
    values = {"oa": [], "aa": [], "kappa": []}
    for run in completed:
        metrics = (run.summary or {}).get("metrics") or {}
        for key in values:
            if metrics.get(key) is not None:
                values[key].append(float(metrics[key]))
    import numpy as np

    aggregate = {
        key: {
            "mean": float(np.mean(vals)) if vals else None,
            "std": float(np.std(vals, ddof=0)) if vals else None,
            "min": float(np.min(vals)) if vals else None,
            "max": float(np.max(vals)) if vals else None,
            "count": len(vals),
        }
        for key, vals in values.items()
    }
    model = session.get(ModelRegistry, group.model_id) if group.model_id else None
    version = (
        session.get(DatasetVersion, group.dataset_version_id)
        if group.dataset_version_id
        else None
    )
    payload = {
        "id": group.id,
        "name": group.name,
        "stage": group.stage,
        "notes": group.notes,
        "seeds": group.seeds,
        "base_params": group.base_params,
        "created_at": group.created_at.isoformat() if group.created_at else None,
        "aggregate": aggregate,
        "model": {"id": model.id, "slug": model.slug, "name": model.name} if model else None,
        "dataset": {
            "version_id": version.id,
            "version": version.version,
            "dataset_id": version.dataset_id,
        }
        if version
        else None,
        "run_count": len(runs),
        "runs": [run_summary(session, run) for run in (runs if detail else runs)],
    }
    return payload


def comparison_summary(session: Session, comparison: Comparison, detail: bool = False) -> dict:
    payload = {
        "id": comparison.id,
        "name": comparison.name,
        "run_ids": comparison.run_ids,
        "group_ids": comparison.group_ids,
        "options": comparison.options,
        "notes": comparison.notes,
        "created_at": comparison.created_at.isoformat() if comparison.created_at else None,
    }
    if detail:
        payload["runs"] = [
            run_summary(session, run, detail=True)
            for run in (
                session.get(Run, rid) for rid in (comparison.run_ids or [])
            )
            if run is not None
        ]
    return payload


def model_asset_summary(session: Session, asset) -> dict:
    run = asset.run
    model = asset.model or (session.get(ModelRegistry, asset.model_id) if asset.model_id else None)
    version = asset.dataset_version
    dataset = session.get(Dataset, version.dataset_id) if version else None
    metrics = run.metrics if run is not None else {}
    checkpoint = asset.checkpoint
    map_url = None
    if run is not None:
        map_artifact = next((item for item in run.artifacts if item.kind == "classification_map"), None)
        if map_artifact is not None:
            map_url = file_url(map_artifact.file_id)
    return {
        "id": asset.id,
        "name": asset.name,
        "notes": asset.notes,
        "run_id": asset.run_id,
        "checkpoint_id": asset.checkpoint_id,
        "created_at": asset.created_at.isoformat() if asset.created_at else None,
        "updated_at": asset.updated_at.isoformat() if asset.updated_at else None,
        "model": {
            "id": model.id,
            "slug": model.slug,
            "name": model.name,
            "family": model.family,
            "base_model": model.base_model or model.name,
            "variant_label": model.variant_label or "",
        }
        if model
        else None,
        "dataset": {
            "id": dataset.id,
            "slug": dataset.slug,
            "name": dataset.name,
            "version": version.version,
            "version_id": version.id,
            "classes": version.classes,
            "class_names": version.class_names,
        }
        if dataset and version
        else None,
        "run": {
            "id": run.id,
            "name": run.name,
            "seed": run.seed,
            "status": run.status,
            "stage": run.stage,
            "split_fingerprint": run.split_fingerprint,
            "duration_sec": run.duration_sec,
            "created_at": run.created_at.isoformat() if run.created_at else None,
        }
        if run
        else None,
        "metrics": metrics,
        "params": run.params if run is not None else {},
        "checkpoint": {
            "id": checkpoint.id,
            "epoch": checkpoint.epoch,
            "file_id": checkpoint.file_id,
            "url": file_url(checkpoint.file_id),
            "download_url": file_url(checkpoint.file_id, download=True),
        }
        if checkpoint
        else None,
        "map_url": map_url,
    }
