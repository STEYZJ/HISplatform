from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Iterable

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..catalog import display_name, find_spec
from ..models import Dataset, DatasetFile, DatasetVersion, utcnow
from ..utils import guess_content_type, slugify
from .dataset_reader import (
    DATA_SUFFIXES,
    LoadedFile,
    align_class_names_to_ids,
    dataset_metadata,
    detect_cube_and_gt,
    load_array_file,
    make_class_names,
)
from .files import register_stored
from .object_store import ObjectStore, get_object_store
from .preview import gt_preview, rgb_preview
from .records import fill_dataset_classes, set_version_warnings

logger = logging.getLogger(__name__)


def collect_data_files(root: Path) -> list[Path]:
    root = Path(root)
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in DATA_SUFFIXES:
            files.append(path)
    return files


def _role_for(path: Path, cube_file: Path | None, gt_file: Path | None) -> str:
    if cube_file and path == cube_file and gt_file and path == gt_file:
        return "cube_gt"
    if cube_file and path == cube_file:
        return "cube"
    if gt_file and path == gt_file:
        return "gt"
    name = path.name.lower()
    if ("train" in name or "test" in name or "val" in name) and path.suffix.lower() in {
        ".mat",
        ".npy",
        ".npz",
    }:
        return "split_mask"
    return "other"


def _load_for_detection(files: Iterable[Path]) -> list[LoadedFile]:
    loaded: list[LoadedFile] = []
    for path in files:
        suffix = path.suffix.lower()
        if suffix not in {".mat", ".npy", ".npz", ".tif", ".tiff"}:
            continue
        # Avoid loading obvious split masks or text files as cube candidates.
        name = path.name.lower()
        if suffix in {".mat", ".npy", ".npz"} and (
            ("train" in name or "test" in name) and "gt" not in name
        ):
            continue
        loaded.append(load_array_file(path))
    return loaded


def _next_version(session: Session, dataset_id: int) -> int:
    current = session.scalar(
        select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == dataset_id)
    )
    return int(current or 0) + 1


def ingest_dataset_dir(
    session: Session,
    source_dir: Path | str,
    *,
    slug: str | None = None,
    name: str | None = None,
    version_increment: bool = True,
    store: ObjectStore | None = None,
) -> DatasetVersion:
    """Copy one dataset directory into object storage and register it."""
    source_dir = Path(source_dir)
    if not source_dir.is_dir():
        raise ValueError(f"Not a dataset directory: {source_dir}")
    store = store or get_object_store()
    files = collect_data_files(source_dir)
    if not files:
        raise ValueError(f"No supported data files under {source_dir}")

    loaded = _load_for_detection(files)
    detected = detect_cube_and_gt(loaded)
    if detected.cube is None:
        raise ValueError(f"Could not detect a 3-D hyperspectral cube under {source_dir}")

    cube = detected.cube
    gt = detected.gt
    if gt is not None and tuple(np.asarray(gt).shape[:2]) != tuple(cube.shape[:2]):
        raise ValueError(
            f"GT spatial shape {tuple(np.asarray(gt).shape[:2])} != cube spatial shape "
            f"{tuple(cube.shape[:2])}; refusing to mark dataset ready"
        )
    meta = dataset_metadata(cube, gt)
    classes = int(meta.get("classes", 0))

    dataset_slug = slugify(slug or source_dir.name)
    spec = find_spec(dataset_slug) or find_spec(source_dir.name)
    if spec:
        dataset_slug = spec.slug
    display = name or (spec.name if spec else display_name(source_dir.name))

    dataset = session.scalar(select(Dataset).where(Dataset.slug == dataset_slug))
    if dataset is None:
        dataset = Dataset(
            slug=dataset_slug,
            name=display,
            description=(spec.description if spec else f"Imported from {source_dir}"),
            source=str(source_dir),
            builtin=bool(spec),
            default_patch_size=(spec.default_patch_size if spec else 13),
        )
        session.add(dataset)
        session.flush()
    else:
        dataset.updated_at = utcnow()
        dataset.source = str(source_dir)

    version_number = _next_version(session, dataset.id) if version_increment else 1
    class_names = make_class_names(dataset_slug, classes) if classes else []
    if not class_names and dataset.latest_version:
        class_names = list(dataset.latest_version.class_names)
    if classes:
        class_names = align_class_names_to_ids(class_names, meta.get("class_ids") or meta.get("class_counts"))
    dataset.name = dataset.name or display

    version = DatasetVersion(
        dataset_id=dataset.id,
        version=version_number,
        height=int(meta["shape"][0]),
        width=int(meta["shape"][1]),
        bands=int(meta["bands"]),
        dtype=meta.get("dtype", ""),
        status="ready" if gt is not None else "needs_gt",
    )
    session.add(version)
    session.flush()
    fill_dataset_classes(session, version, class_names, meta.get("class_counts", {}))
    set_version_warnings(session, version, detected.warnings)

    file_records: dict[Path, FileRecord] = {}
    for path in files:
        relative = path.relative_to(source_dir).as_posix()
        key = f"datasets/{dataset_slug}/v{version_number}/raw/{relative}"
        record = register_stored(
            session,
            store.put_file(key, path, filename=path.name),
            filename=path.name,
            content_type=guess_content_type(path.name),
        )
        file_records[path] = record
        role = _role_for(path, detected.cube_file, detected.gt_file)
        session.add(
            DatasetFile(
                version_id=version.id,
                file_id=record.id,
                role=role,
                relative_path=relative,
                array_key=(
                    detected.cube_key
                    if path == detected.cube_file
                    else detected.gt_key if path == detected.gt_file else ""
                ),
            )
        )

    # Preview images are derived artifacts and are stored next to the raw files.
    preview_keys: dict[str, str] = {}
    rgb_key = f"datasets/{dataset_slug}/v{version_number}/derived/preview_rgb.png"
    rgb_record = register_stored(
        session,
        store.put_bytes(rgb_key, rgb_preview(cube), content_type="image/png"),
        filename="preview_rgb.png",
        content_type="image/png",
    )
    session.add(
        DatasetFile(
            version_id=version.id,
            file_id=rgb_record.id,
            role="preview_rgb",
            relative_path="derived/preview_rgb.png",
        )
    )
    preview_keys["rgb"] = rgb_key

    if gt is not None:
        gt_key = f"datasets/{dataset_slug}/v{version_number}/derived/gt.png"
        gt_record = register_stored(
            session,
            store.put_bytes(gt_key, gt_preview(gt), content_type="image/png"),
            filename="gt.png",
            content_type="image/png",
        )
        session.add(
            DatasetFile(
                version_id=version.id,
                file_id=gt_record.id,
                role="preview_gt",
                relative_path="derived/gt.png",
            )
        )
        preview_keys["gt"] = gt_key

    session.flush()
    logger.info(
        "Ingested %s v%d: shape=%s classes=%d files=%d",
        dataset_slug,
        version_number,
        version.shape,
        classes,
        len(files),
    )
    return version


def discover_dataset_dirs(source_root: Path | str) -> list[Path]:
    source_root = Path(source_root)
    dirs: list[Path] = []
    if not source_root.is_dir():
        return dirs
    for child in sorted(source_root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if collect_data_files(child):
            dirs.append(child)
    return dirs


def ingest_all(
    session: Session,
    source_root: Path | str,
    *,
    store: ObjectStore | None = None,
    skip_existing: bool = True,
) -> list[dict]:
    results: list[dict] = []
    for directory in discover_dataset_dirs(source_root):
        spec = find_spec(directory.name)
        slug = spec.slug if spec else slugify(directory.name)
        existing = session.scalar(select(Dataset).where(Dataset.slug == slug))
        if existing and skip_existing:
            results.append({"dataset": slug, "status": "skipped", "reason": "already ingested"})
            continue
        try:
            version = ingest_dataset_dir(session, directory, store=store)
            results.append(
                {
                    "dataset": version.dataset_id,
                    "slug": slug,
                    "status": "ok",
                    "version": version.version,
                    "shape": version.shape,
                    "classes": version.classes,
                }
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.exception("Failed to ingest %s", directory)
            results.append({"dataset": slug, "status": "error", "reason": str(exc)})
    return results
