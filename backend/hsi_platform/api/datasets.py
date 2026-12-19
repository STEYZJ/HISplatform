from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..catalog import find_spec
from ..config import get_settings
from ..db import get_db
from ..models import Dataset, DatasetFile, DatasetVersion, FileRecord, Run, Split, utcnow
from ..schemas import DatasetIngestRequest, DatasetPatch, SplitCreate
from ..services.app_settings import get_app_settings
from ..services.auth import require_admin, require_user
from ..services.agent.task_queue import enqueue_task, get_agent_task_worker
from ..services.dataset_archives import (
    MAX_ARCHIVE_BYTES,
    extract_dataset_archive,
    is_dataset_archive,
)
from ..services.dataset_ingest import discover_dataset_dirs, ingest_all, ingest_dataset_dir
from ..services.dataset_reader import align_class_names_to_ids
from ..services.files import cleanup_orphan_files
from ..services.object_store import get_object_store
from ..services.quotas import ensure_storage_quota
from ..utils import repair_filename_encoding, slugify
from ..services.splits import create_split_record
from ..services.records import fill_dataset_classes
from ..services.upload_limits import MAX_UPLOAD_BYTES, limit_label
from .serializers import dataset_summary, dataset_version_summary, file_url, split_summary

router = APIRouter(prefix="/api", tags=["datasets"])


def _get_dataset(session: Session, dataset_id: int) -> Dataset:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None or dataset.deleted_at is not None:
        raise HTTPException(404, "Dataset not found")
    return dataset


def _get_version(session: Session, version_id: int) -> DatasetVersion:
    version = session.get(DatasetVersion, version_id)
    if version is None:
        raise HTTPException(404, "Dataset version not found")
    dataset = session.get(Dataset, version.dataset_id)
    if dataset is None or dataset.deleted_at is not None:
        raise HTTPException(404, "Dataset version not found")
    return version


def _autopilot_mode(session: Session, key: str) -> str:
    values = get_app_settings(session)
    mode = str(values.get(key) or "off")
    if not values.get("autopilot.enabled", True) and mode == "agent":
        return "off"
    return mode


def _enqueue_dataset_bridge(
    session: Session, dataset_ids: list[int], created_by: int | None
) -> int | None:
    if not dataset_ids:
        return None
    task = enqueue_task(
        session,
        kind="dataset_bridge",
        title=f"数据集自动桥接分析（{len(dataset_ids)} 个）",
        target_type="dataset",
        target_id=dataset_ids[0],
        input_payload={"dataset_ids": dataset_ids},
        created_by=created_by,
        dedupe_key="dataset_bridge:" + ",".join(map(str, dataset_ids[:20])),
    )
    session.commit()
    get_agent_task_worker().wake()
    return task.id


@router.get("/datasets")
def list_datasets(session: Session = Depends(get_db)):
    datasets = session.scalars(
        select(Dataset).where(Dataset.deleted_at.is_(None)).order_by(Dataset.name)
    ).all()
    return [dataset_summary(session, item) for item in datasets]


@router.post("/datasets/ingest")
def ingest_datasets(payload: DatasetIngestRequest, session: Session = Depends(get_db), user=Depends(require_user)):
    settings = get_settings()
    root = Path(payload.source_root or settings.dataset_source_root)
    if not root.is_dir():
        raise HTTPException(400, f"Source root does not exist: {root}")
    directories = discover_dataset_dirs(root)
    pending_bytes = 0
    user_id_for_owner = getattr(user, "id", None)
    user_role = getattr(user, "role", "")
    for directory in directories:
        spec = find_spec(directory.name)
        slug = spec.slug if spec else slugify(directory.name)
        existing = session.scalar(select(Dataset).where(Dataset.slug == slug))
        if existing is not None and user_id_for_owner is not None and user_role != "admin":
            if existing.owner_id is not None and existing.owner_id != user_id_for_owner:
                raise HTTPException(403, f"无权向其他用户的数据集追加版本：{slug}")
            if existing.builtin:
                raise HTTPException(403, f"内置数据集仅管理员可追加版本：{slug}")
            if existing.owner_id is None:
                existing.owner_id = user_id_for_owner
                session.commit()
        if payload.skip_existing:
            if existing is not None:
                continue
        pending_bytes += _directory_bytes(directory)
    if pending_bytes > 0:
        ensure_storage_quota(session, user, pending_bytes)
    results = ingest_all(session, root, skip_existing=payload.skip_existing)
    owner_id = getattr(user, "id", None)
    if owner_id is not None:
        for item in results:
            if item.get("status") != "ok":
                continue
            dataset_id = item.get("dataset")
            if dataset_id is None or item.get("version") != 1:
                continue
            dataset = session.get(Dataset, int(dataset_id))
            if dataset is not None and dataset.owner_id is None:
                dataset.owner_id = owner_id
    session.commit()
    mode = _autopilot_mode(session, "autopilot.dataset_bridge")
    task_id = None
    if mode == "agent":
        dataset_ids = sorted({
            int(item["dataset"]) for item in results
            if item.get("dataset") and item.get("status") != "skipped"
        })
        task_id = _enqueue_dataset_bridge(session, dataset_ids, getattr(user, "id", None))
    return {"results": results, "autopilot": mode, "task_id": task_id}


def _directory_bytes(root: Path) -> int:
    """Total size of regular files below ``root`` (conservative quota estimate)."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            try:
                total += (Path(dirpath) / filename).stat().st_size
            except OSError:
                continue
    return total


def _unique_upload_path(root: Path, filename: str) -> Path:
    target = root / filename
    stem, suffix = target.stem, target.suffix
    index = 2
    while target.exists():
        target = root / f"{stem}_{index}{suffix}"
        index += 1
    return target


def _merge_extracted(source_root: Path, target_root: Path) -> None:
    for path in sorted(source_root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source_root)
        target = target_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target = _unique_upload_path(target.parent, target.name)
        shutil.move(str(path), target)


def _resolve_upload_root(temp_dir: Path) -> Path:
    """Unwrap a single top-level folder so stored paths stay relative to the dataset."""
    root = temp_dir
    while True:
        entries = [entry for entry in root.iterdir() if not entry.name.startswith(".")]
        if len(entries) != 1 or not entries[0].is_dir():
            return root
        root = entries[0]


@router.post("/datasets/upload")
def upload_dataset(
    name: str = Form(...),
    slug: str | None = Form(None),
    files: list[UploadFile] = File(...),
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    if not files:
        raise HTTPException(400, "No files uploaded")
    settings = get_settings()
    known_total = 0
    for upload in files:
        size = getattr(upload, "size", None)
        if size is not None:
            known_total += max(0, int(size))
    if known_total > 0:
        ensure_storage_quota(session, user, known_total)
    existing_dataset = session.scalar(
        select(Dataset).where(Dataset.slug == slugify(slug or name))
    )
    user_id_for_owner = getattr(user, "id", None)
    user_role = getattr(user, "role", "")
    if existing_dataset is not None and user_id_for_owner is not None and user_role != "admin":
        if existing_dataset.owner_id is not None and existing_dataset.owner_id != user_id_for_owner:
            raise HTTPException(403, "无权向其他用户的数据集追加版本")
        if existing_dataset.builtin:
            raise HTTPException(403, "内置数据集仅管理员可追加版本")
        if existing_dataset.owner_id is None:
            existing_dataset.owner_id = user_id_for_owner
            session.commit()
    temp_root = settings.data_dir / "tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_dir = temp_root / f"upload_{uuid.uuid4().hex}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    try:
        written_total = 0
        for index, upload in enumerate(files):
            filename = Path(repair_filename_encoding(upload.filename or "file.bin")).name
            if not filename:
                continue
            size = getattr(upload, "size", None)
            if size is not None and size > MAX_UPLOAD_BYTES:
                label = "压缩包" if is_dataset_archive(filename) else "文件"
                raise HTTPException(
                    400, f"{label} {filename} 超过 {limit_label(MAX_UPLOAD_BYTES)} 上限"
                )
            target = _unique_upload_path(temp_dir, filename)
            written = 0
            with open(target, "wb") as handle:
                while chunk := upload.file.read(1024 * 1024):
                    written += len(chunk)
                    if written > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            400,
                            f"文件 {filename} 超过 {limit_label(MAX_UPLOAD_BYTES)} 上限",
                        )
                    handle.write(chunk)
            written_total += written
            if not is_dataset_archive(filename):
                continue
            extract_dir = temp_dir / f"_extract_{index}"
            try:
                extracted = extract_dataset_archive(target, extract_dir)
                if extracted == 0:
                    raise HTTPException(400, f"压缩包 {filename} 内没有可识别的数据文件")
                _merge_extracted(extract_dir, temp_dir)
            finally:
                shutil.rmtree(extract_dir, ignore_errors=True)
                target.unlink(missing_ok=True)
        source_root = _resolve_upload_root(temp_dir)
        if not source_root.is_dir():
            raise HTTPException(400, "无法确定数据集目录")
        source_bytes = _directory_bytes(source_root)
        ensure_storage_quota(session, user, max(written_total, source_bytes))
        version = ingest_dataset_dir(session, source_root, slug=slug or name, name=name)
        owner_id = getattr(user, "id", None)
        if owner_id is not None and version.version == 1:
            dataset_record = session.get(Dataset, version.dataset_id)
            if dataset_record is not None and dataset_record.owner_id is None:
                dataset_record.owner_id = owner_id
        session.commit()
        dataset = _get_dataset(session, version.dataset_id)
        payload = dataset_summary(session, dataset, include_versions=True)
        mode = _autopilot_mode(session, "autopilot.dataset_bridge")
        if mode == "agent":
            payload["autopilot"] = "agent"
            payload["task_id"] = _enqueue_dataset_bridge(
                session, [dataset.id], getattr(user, "id", None)
            )
        else:
            payload["autopilot"] = mode
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        session.rollback()
        raise HTTPException(400, f"Ingestion failed: {exc}") from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: int, session: Session = Depends(get_db)):
    dataset = _get_dataset(session, dataset_id)
    return dataset_summary(session, dataset, include_versions=True)


@router.patch("/datasets/{dataset_id}")
def patch_dataset(dataset_id: int, payload: DatasetPatch, session: Session = Depends(get_db)):
    dataset = _get_dataset(session, dataset_id)
    if payload.name is not None:
        dataset.name = payload.name
    if payload.description is not None:
        dataset.description = payload.description
    if payload.notes is not None:
        dataset.notes = payload.notes
    if payload.default_patch_size is not None:
        dataset.default_patch_size = payload.default_patch_size
    if payload.class_names is not None:
        latest = session.scalar(
            select(DatasetVersion)
            .where(DatasetVersion.dataset_id == dataset.id)
            .order_by(DatasetVersion.version.desc())
        )
        if latest and latest.classes and len(payload.class_names) != latest.classes:
            raise HTTPException(400, f"Expected {latest.classes} class names")
        if latest:
            aligned_names = align_class_names_to_ids(payload.class_names, latest.class_counts)
            fill_dataset_classes(session, latest, aligned_names, latest.class_counts)
    session.commit()
    return dataset_summary(session, dataset, include_versions=True)


@router.delete("/datasets/{dataset_id}")
def delete_dataset(
    dataset_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    dataset = _get_dataset(session, dataset_id)
    versions = session.scalars(
        select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)
    ).all()
    version_ids = [version.id for version in versions]
    run_count = int(session.scalar(
        select(func.count(Run.id)).where(Run.dataset_version_id.in_(version_ids))
    ) or 0) if version_ids else 0
    if run_count:
        dataset.deleted_at = utcnow()
        dataset.updated_at = utcnow()
        session.commit()
        return {"ok": True, "mode": "hidden", "run_count": run_count}
    store = get_object_store()
    file_ids: list[int] = []
    for version in versions:
        for item in version.files:
            if item.file_id is not None:
                file_ids.append(item.file_id)
            try:
                store.delete(item.file.object_key)
            except Exception:
                pass
        for split in version.splits:
            if split.file_id:
                file_ids.append(split.file_id)
                record = session.get(FileRecord, split.file_id)
                if record:
                    try:
                        store.delete(record.object_key)
                    except Exception:
                        pass
    session.delete(dataset)
    # Flush cascaded dataset_files/splits deletions before checking references.
    session.flush()
    unique_file_ids = list(dict.fromkeys(file_ids))
    if unique_file_ids:
        cleanup_orphan_files(session, unique_file_ids)
    session.commit()
    return {"ok": True, "mode": "deleted", "run_count": 0}


@router.get("/datasets/{dataset_id}/versions")
def list_versions(dataset_id: int, session: Session = Depends(get_db)):
    dataset = _get_dataset(session, dataset_id)
    versions = session.scalars(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
    ).all()
    return [dataset_version_summary(session, version) for version in versions]


@router.get("/dataset-versions/{version_id}")
def get_version(version_id: int, session: Session = Depends(get_db)):
    version = _get_version(session, version_id)
    return dataset_version_summary(session, version)


@router.get("/dataset-versions/{version_id}/files")
def list_version_files(version_id: int, session: Session = Depends(get_db)):
    version = _get_version(session, version_id)
    return [
        {
            "id": item.id,
            "role": item.role,
            "relative_path": item.relative_path,
            "array_key": item.array_key,
            "size": item.file.size,
            "sha256": item.file.sha256,
            "file_id": item.file_id,
            "url": file_url(item.file_id),
            "download_url": file_url(item.file_id, download=True),
        }
        for item in version.files
    ]


@router.get("/dataset-versions/{version_id}/splits")
def list_version_splits(version_id: int, session: Session = Depends(get_db)):
    version = _get_version(session, version_id)
    splits = session.scalars(
        select(Split).where(Split.dataset_version_id == version.id).order_by(Split.id.desc())
    ).all()
    return [split_summary(split) for split in splits]


@router.post("/dataset-versions/{version_id}/splits")
def create_split(version_id: int, payload: SplitCreate, session: Session = Depends(get_db)):
    version = _get_version(session, version_id)
    method = payload.method
    if method in {"fixed_count", "stratified_fixed_count"} and payload.train_count_per_class is None:
        raise HTTPException(400, "train_count_per_class is required for fixed-count splits")
    config = payload.model_dump()
    try:
        split = create_split_record(session, version, config, name=payload.name)
        session.commit()
    except Exception as exc:
        session.rollback()
        raise HTTPException(400, f"Split creation failed: {exc}") from exc
    return split_summary(split)


@router.delete("/splits/{split_id}")
def delete_split(split_id: int, session: Session = Depends(get_db)):
    split = session.get(Split, split_id)
    if split is None:
        raise HTTPException(404, "Split not found")
    if split.file_id:
        record = session.get(FileRecord, split.file_id)
        if record:
            try:
                get_object_store().delete(record.object_key)
            except Exception:
                pass
    session.delete(split)
    session.commit()
    return {"ok": True}
