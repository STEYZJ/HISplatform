from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Dataset, DatasetFile, DatasetVersion, FileRecord
from ..utils import read_json, sha256_file, write_json
from .dataset_reader import load_array_file, normalize_cube_layout
from .object_store import ObjectStore, get_object_store

logger = logging.getLogger(__name__)


def get_dataset_version(session: Session, version_id: int) -> DatasetVersion | None:
    return session.get(DatasetVersion, version_id)


def latest_version(session: Session, dataset_id: int) -> DatasetVersion | None:
    return session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id)
        .order_by(DatasetVersion.version.desc())
    )


def version_dir(version: DatasetVersion, root: Path | None = None) -> Path:
    settings = get_settings()
    root = root or (settings.cache_dir / "datasets")
    return root / f"v{version.id}"


def _version_manifest_entries(version: DatasetVersion) -> list[dict]:
    entries: list[dict] = []
    for item in version.files:
        if item.role.startswith("preview_"):
            continue
        record: FileRecord | None = item.file
        if record is None:
            continue
        entries.append(
            {
                "path": item.relative_path,
                "role": item.role,
                "sha256": record.sha256 or "",
                "size": int(record.size or 0),
            }
        )
    return entries


def _clear_directory(target: Path) -> None:
    if not target.exists():
        target.mkdir(parents=True, exist_ok=True)
        return
    for entry in list(target.iterdir()):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            try:
                entry.unlink()
            except OSError:
                pass


def _cache_manifest_valid(target: Path, marker: Path, version: DatasetVersion) -> bool:
    if not marker.is_file():
        return False
    try:
        data = read_json(marker, {}) or {}
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    if data.get("version_id") != version.id or data.get("dataset_id") != version.dataset_id:
        return False
    expected = _version_manifest_entries(version)
    cached = data.get("files")
    if not isinstance(cached, list) or len(cached) != len(expected):
        return False
    cached_by_path = {
        str(item.get("path")): item
        for item in cached
        if isinstance(item, dict) and item.get("path") is not None
    }
    if len(cached_by_path) != len(expected):
        return False
    for entry in expected:
        cached_entry = cached_by_path.get(entry["path"])
        if cached_entry is None:
            return False
        if str(cached_entry.get("sha256") or "") != entry["sha256"]:
            return False
        if str(cached_entry.get("role") or "") != entry["role"]:
            return False
        try:
            cached_size = int(cached_entry.get("size"))
        except (TypeError, ValueError):
            return False
        if cached_size != entry["size"]:
            return False
        dest = target / entry["path"]
        if not dest.is_file():
            return False
        try:
            stat_size = dest.stat().st_size
        except OSError:
            return False
        if entry["size"] > 0 and stat_size != entry["size"]:
            return False
        if entry["sha256"] and sha256_file(dest) != entry["sha256"]:
            return False
    return True


def _download_version_files(
    session: Session, version: DatasetVersion, store: ObjectStore, target: Path
) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    marker = target / ".materialized.json"
    if _cache_manifest_valid(target, marker, version):
        return target
    # Cached manifest/file is missing, stale, or tampered: recompute from
    # object storage instead of trusting partially valid local files.
    _clear_directory(target)
    marker = target / ".materialized.json"

    expected = _version_manifest_entries(version)
    for item in version.files:
        if item.role.startswith("preview_"):
            continue
        record: FileRecord = item.file
        dest = target / item.relative_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.is_file() or (record.sha256 and sha256_file(dest) != record.sha256):
            store.download_to(record.object_key, dest)
        if record.sha256 and sha256_file(dest) != record.sha256:
            raise IOError(f"Checksum mismatch for {item.relative_path}")
        if record.size and dest.stat().st_size != int(record.size):
            raise IOError(
                f"Size mismatch for {item.relative_path}: expected {record.size}, "
                f"got {dest.stat().st_size}"
            )

    write_json(
        marker,
        {
            "version_id": version.id,
            "dataset_id": version.dataset_id,
            "files": expected,
        },
    )
    return target


def materialize_version(
    session: Session,
    version: DatasetVersion,
    store: ObjectStore | None = None,
    target_root: Path | None = None,
) -> Path:
    store = store or get_object_store()
    return _download_version_files(session, version, store, version_dir(version, target_root))


def materialize_external_root(
    session: Session,
    version: DatasetVersion,
    store: ObjectStore | None = None,
) -> Path:
    """Materialize a version under HSI_DATA_ROOT/<dataset slug>/ for external repos."""
    settings = get_settings()
    store = store or get_object_store()
    dataset = session.get(Dataset, version.dataset_id)
    assert dataset is not None
    target = settings.cache_dir / "hsi_data" / dataset.slug
    return _download_version_files(session, version, store, target)


def _pick_array(
    loaded_arrays: dict[str, np.ndarray], preferred_key: str, kind: str
) -> np.ndarray:
    if preferred_key and preferred_key in loaded_arrays:
        return loaded_arrays[preferred_key]
    candidates = list(loaded_arrays.items())
    if kind == "cube":
        candidates = [(k, v) for k, v in candidates if v.ndim == 3]
        candidates.sort(key=lambda item: item[1].size, reverse=True)
    else:
        candidates = [(k, v) for k, v in candidates if v.ndim == 2]
        candidates.sort(key=lambda item: item[1].size, reverse=True)
    if not candidates:
        raise KeyError(f"No {kind} array found")
    return candidates[0][1]


def load_cube_gt(
    session: Session,
    version: DatasetVersion,
    store: ObjectStore | None = None,
) -> tuple[np.ndarray, np.ndarray | None, dict]:
    cache = materialize_version(session, version, store)
    cube_file = next((f for f in version.files if f.role in {"cube", "cube_gt"}), None)
    gt_file = next((f for f in version.files if f.role in {"gt", "cube_gt"}), None)
    meta = dict(version.meta or {})
    if cube_file is None:
        raise ValueError("Dataset version has no cube file")
    cube_path = cache / cube_file.relative_path
    loaded = load_array_file(cube_path)
    if loaded.error:
        raise IOError(loaded.error)
    cube = normalize_cube_layout(
        _pick_array(loaded.arrays, meta.get("cube_key", "") or cube_file.array_key, "cube")
    )
    gt = None
    if gt_file is not None:
        gt_path = cache / gt_file.relative_path
        loaded_gt = load_array_file(gt_path)
        if not loaded_gt.error:
            gt = _pick_array(
                loaded_gt.arrays, meta.get("gt_key", "") or gt_file.array_key, "gt"
            )
            if gt is not None and tuple(np.asarray(gt).shape[:2]) != tuple(cube.shape[:2]):
                raise ValueError(
                    f"GT spatial shape {tuple(np.asarray(gt).shape[:2])} != cube spatial "
                    f"shape {tuple(cube.shape[:2])}"
                )
    return cube, gt, meta


def dataset_file_path(session: Session, item: DatasetFile, store: ObjectStore | None = None) -> Path:
    version = session.get(DatasetVersion, item.version_id)
    assert version is not None
    cache = materialize_version(session, version, store)
    return cache / item.relative_path


def find_split_mask(
    session: Session, version: DatasetVersion, sample_size: int, kind: str
) -> DatasetFile | None:
    kind = kind.lower()
    for item in version.files:
        name = Path(item.relative_path).name.lower()
        if item.role != "split_mask":
            continue
        if kind in name and str(sample_size) in name:
            return item
        if kind in name and name.endswith((".mat", ".npy", ".npz")):
            return item
    return None


def load_mask_array(session: Session, item: DatasetFile, store: ObjectStore | None = None) -> np.ndarray:
    path = dataset_file_path(session, item, store)
    loaded = load_array_file(path)
    if loaded.error:
        raise IOError(loaded.error)
    candidates = [(k, v) for k, v in loaded.arrays.items() if v.ndim == 2]
    if not candidates:
        raise KeyError(f"No 2-D mask in {path}")
    candidates.sort(key=lambda item: item[1].size, reverse=True)
    return candidates[0][1]
