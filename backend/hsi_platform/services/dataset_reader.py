from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

DATA_SUFFIXES = {".mat", ".npy", ".npz", ".tif", ".tiff", ".hdr", ".img", ".txt", ".csv", ".json"}


@dataclass
class LoadedFile:
    path: Path
    arrays: dict[str, np.ndarray] = field(default_factory=dict)
    error: str = ""


@dataclass
class DetectedDataset:
    cube: np.ndarray | None
    gt: np.ndarray | None
    cube_file: Path | None
    cube_key: str = ""
    gt_file: Path | None = None
    gt_key: str = ""
    warnings: list[str] = field(default_factory=list)


def load_array_file(path: Path) -> LoadedFile:
    suffix = path.suffix.lower()
    try:
        if suffix == ".mat":
            return LoadedFile(path=path, arrays=_load_mat(path))
        if suffix == ".npy":
            return LoadedFile(path=path, arrays={path.stem: np.load(path, allow_pickle=False)})
        if suffix == ".npz":
            with np.load(path, allow_pickle=False) as data:
                return LoadedFile(path=path, arrays={k: data[k] for k in data.files})
        if suffix in {".tif", ".tiff"}:
            import tifffile

            arr = tifffile.imread(path)
            return LoadedFile(path=path, arrays={path.stem: arr})
    except Exception as exc:
        logger.warning("Could not read %s: %s", path, exc)
        return LoadedFile(path=path, error=str(exc))
    return LoadedFile(path=path, error=f"Unsupported suffix: {suffix}")


def _load_mat(path: Path) -> dict[str, np.ndarray]:
    try:
        from scipy.io import loadmat

        data = loadmat(path)
        arrays: dict[str, np.ndarray] = {}
        for key, value in data.items():
            if key.startswith("__"):
                continue
            array = _to_array(value)
            if array is not None:
                arrays[key] = array
        if arrays:
            return arrays
    except NotImplementedError:
        pass  # MATLAB v7.3 -> HDF5
    except Exception as exc:
        logger.debug("scipy loadmat failed for %s: %s", path, exc)

    import h5py

    arrays = {}
    with h5py.File(path, "r") as handle:

        def visit(name: str, node: Any) -> None:
            if isinstance(node, h5py.Dataset):
                try:
                    array = np.asarray(node[()])
                except Exception:
                    return
                if np.issubdtype(array.dtype, np.number):
                    arrays[name.split("/")[-1]] = array

        handle.visititems(visit)
    return arrays


def _to_array(value: Any) -> np.ndarray | None:
    try:
        array = np.asarray(value)
    except Exception:
        return None
    if not np.issubdtype(array.dtype, np.number):
        return None
    if array.ndim == 0 or array.size == 0:
        return None
    if array.ndim > 4:
        array = np.squeeze(array)
    while array.ndim > 3 and 1 in array.shape:
        array = np.squeeze(array, axis=int(np.where(np.array(array.shape) == 1)[0][0]))
    return array


def _looks_like_gt(array: np.ndarray) -> bool:
    if array.ndim != 2:
        return False
    if not np.issubdtype(array.dtype, np.integer):
        # Some GT files are float but integral.
        finite = array[np.isfinite(array)]
        if finite.size == 0 or not np.allclose(finite, np.round(finite)):
            return False
    unique = np.unique(array)
    unique = unique[np.isfinite(unique)]
    return 1 < unique.size <= 512 and np.all(unique >= 0)


def _looks_like_cube(array: np.ndarray) -> bool:
    return array.ndim == 3 and min(array.shape) >= 2 and max(array.shape) >= 16


def normalize_cube_layout(cube: np.ndarray) -> np.ndarray:
    cube = np.asarray(cube)
    if cube.ndim != 3:
        raise ValueError(f"Expected 3-D cube, got shape {cube.shape}")
    h, w, b = cube.shape
    if b < min(h, w) and b <= 512:
        return cube
    if h < min(w, b) and h <= 512:
        return np.moveaxis(cube, 0, -1)
    if w < min(h, b) and w <= 512:
        return np.moveaxis(cube, 1, -1)
    return cube


def _score_cube(name: str, array: np.ndarray) -> float:
    score = float(array.size)
    key = name.lower()
    if "gt" in key or "label" in key or "truth" in key or "class" in key:
        score *= 0.01
    if "corrected" in key or "image" in key or "cube" in key or "data" in key:
        score *= 1.5
    return score


def _score_gt(name: str, array: np.ndarray) -> float:
    score = float(array.size)
    key = name.lower()
    if "gt" in key or "ground" in key or "truth" in key or "label" in key:
        score *= 5.0
    return score


def detect_cube_and_gt(files: list[LoadedFile]) -> DetectedDataset:
    cubes: list[tuple[float, Path, str, np.ndarray]] = []
    gts: list[tuple[float, Path, str, np.ndarray]] = []
    warnings: list[str] = []
    for loaded in files:
        if loaded.error:
            warnings.append(f"{loaded.path.name}: {loaded.error}")
        for key, array in loaded.arrays.items():
            if _looks_like_cube(array):
                cubes.append((_score_cube(key, array), loaded.path, key, array))
            elif _looks_like_gt(array):
                gts.append((_score_gt(key, array), loaded.path, key, array))

    if not cubes:
        return DetectedDataset(None, None, None, warnings=warnings)

    cubes.sort(key=lambda item: item[0], reverse=True)
    _, cube_path, cube_key, cube_raw = cubes[0]
    cube = normalize_cube_layout(cube_raw)
    h, w = cube.shape[:2]

    matching = [item for item in gts if item[3].shape == (h, w)]
    if not matching and gts:
        details = ", ".join(
            f"{path.name}:{key} {tuple(array.shape)}" for _, path, key, array in gts[:5]
        )
        raise ValueError(
            f"GT spatial shape does not match cube spatial shape {(h, w)}; candidates: {details}"
        )
    matching.sort(key=lambda item: item[0], reverse=True)
    gt = None
    gt_file = None
    gt_key = ""
    if matching:
        _, gt_file, gt_key, gt = matching[0]
        if gt.shape != (h, w):
            raise ValueError(
                f"GT spatial shape {tuple(gt.shape)} != cube spatial shape {(h, w)}"
            )
    else:
        warnings.append("No 2-D ground-truth array detected.")
    return DetectedDataset(
        cube=cube,
        gt=gt,
        cube_file=cube_path,
        cube_key=cube_key,
        gt_file=gt_file,
        gt_key=gt_key,
        warnings=warnings,
    )


def class_ids_from_counts(class_counts: dict | None) -> list[int]:
    """Sorted original (non-zero) GT class IDs stored in a dataset version."""
    ids = []
    for key in (class_counts or {}):
        try:
            value = int(key)
        except (TypeError, ValueError):
            continue
        if value > 0:
            ids.append(value)
    return sorted(set(ids))


def class_ids_from_gt(gt: np.ndarray | None) -> list[int]:
    if gt is None:
        return []
    array = np.asarray(gt)
    if not array.size:
        return []
    if array.dtype.kind == "f":
        finite = array[np.isfinite(array)]
        if finite.size == 0 or not np.all(finite == np.floor(finite)):
            raise ValueError("数据集 GT 必须为整数类别标签")
        array = finite.astype(np.int64)
    else:
        array = array.astype(np.int64, copy=False)
    values = np.unique(array)
    return sorted(int(v) for v in values if int(v) > 0)


def resolve_class_ids(version=None, gt: np.ndarray | None = None) -> list[int]:
    """Return original GT class IDs sorted; internal indices are 0..K-1."""
    ids = class_ids_from_counts(getattr(version, "class_counts", {}) if version is not None else {})
    if not ids and gt is not None:
        ids = class_ids_from_gt(gt)
    if not ids and version is not None:
        try:
            count = int(getattr(version, "classes", 0) or 0)
        except (TypeError, ValueError):
            count = 0
        if count > 0:
            ids = list(range(1, count + 1))
    return ids


def class_index_map(class_ids: list[int]) -> dict[int, int]:
    return {int(class_id): index for index, class_id in enumerate(sorted(int(c) for c in class_ids))}


def map_original_to_internal(values: np.ndarray, class_ids: list[int]) -> np.ndarray:
    """Map original GT class IDs to contiguous internal labels; unknown/0 -> -1."""
    array = np.asarray(values)
    if array.dtype.kind == "f":
        finite = array[np.isfinite(array)]
        if finite.size and not np.all(finite == np.floor(finite)):
            raise ValueError("数据集 GT 必须为整数类别标签")
    out = np.full(array.shape, -1, dtype=np.int64)
    ids = sorted(int(c) for c in class_ids)
    if not ids:
        return out
    ints = np.asarray(array, dtype=np.int64)
    id_array = np.asarray(ids, dtype=np.int64)
    pos = np.searchsorted(id_array, ints)
    clipped = np.clip(pos, 0, len(ids) - 1)
    matched = (pos < len(ids)) & (id_array[clipped] == ints) & (ints > 0)
    out[matched] = pos[matched]
    return out


def align_class_names_to_ids(class_names: list[str], class_ids: list[int] | dict | None) -> list[str]:
    """Build a sparse class-name list indexed by original class_id - 1.

    ``records.fill_dataset_classes`` expects this layout so non-contiguous GT
    IDs (e.g. {1, 2, 5}) get names in sorted-ID internal order instead of a
    fallback "Class <id>" or an accidental shift.
    """
    ids = class_ids_from_counts(class_ids) if isinstance(class_ids, dict) else sorted(
        int(c) for c in (class_ids or []) if int(c) > 0
    )
    if not ids:
        return list(class_names or [])
    max_id = max(ids)
    sparse = [f"Class {index + 1}" for index in range(max_id)]
    for position, original_id in enumerate(ids):
        if 0 <= original_id - 1 < len(sparse):
            if position < len(class_names):
                sparse[original_id - 1] = class_names[position]
            else:
                sparse[original_id - 1] = f"Class {position + 1}"
    return sparse


def dataset_metadata(cube: np.ndarray, gt: np.ndarray | None) -> dict:
    h, w, b = cube.shape
    meta: dict[str, Any] = {
        "shape": [int(h), int(w), int(b)],
        "bands": int(b),
        "dtype": str(cube.dtype),
        "min": float(np.nanmin(cube)) if cube.size else None,
        "max": float(np.nanmax(cube)) if cube.size else None,
        "mean": float(np.nanmean(cube)) if cube.size else None,
    }
    if gt is None:
        meta.update({
            "classes": 0,
            "class_ids": [],
            "class_names": [],
            "class_counts": {},
            "labeled_pixels": 0,
        })
        return meta
    labels = np.asarray(gt)
    unique, counts = np.unique(labels, return_counts=True)
    class_counts = {}
    for value, count in zip(unique.tolist(), counts.tolist()):
        if int(value) == 0:
            continue
        class_counts[str(int(value))] = int(count)
    meta.update(
        {
            "classes": len(class_counts),
            "class_ids": class_ids_from_counts(class_counts),
            "class_counts": class_counts,
            "labeled_pixels": int(sum(class_counts.values())),
            "label_dtype": str(labels.dtype),
        }
    )
    return meta


def make_class_names(slug: str, classes: int) -> list[str]:
    from ..catalog import find_spec

    spec = find_spec(slug)
    if spec and spec.class_names and len(spec.class_names) == classes:
        return list(spec.class_names)
    if spec and spec.class_names and len(spec.class_names) > classes:
        return list(spec.class_names[:classes])
    return [f"Class {i}" for i in range(1, classes + 1)]
