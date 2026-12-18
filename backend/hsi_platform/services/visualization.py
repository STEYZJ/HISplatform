"""分类图 GeoTIFF、像素光谱曲线与数据划分可视化。"""

from __future__ import annotations

import io
import json
import math
from typing import Any

import numpy as np
import tifffile
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Artifact, DatasetVersion
from .object_store import ObjectStore, get_object_store
from .splits import SplitData

MAX_CLASSIFICATION_PIXELS = 100_000_000
MAX_LABEL_FILE_BYTES = 512 * 1024 * 1024
MAX_SPECTRUM_BANDS = 2048
MAX_SPLIT_MAP_SIDE = 1200

UNLABELED_COLOR = (240, 240, 240)
TRAIN_COLOR = (0, 120, 255)
VAL_COLOR = (255, 165, 0)
TEST_COLOR = (0, 180, 80)


def find_classification_labels_artifact(
    session: Session, run_id: int
) -> Artifact | None:
    artifacts = session.scalars(
        select(Artifact)
        .where(Artifact.run_id == run_id)
        .order_by(Artifact.id.desc())
    ).all()
    for artifact in artifacts:
        name = (artifact.name or "").lower()
        if artifact.kind == "classification_labels" or name.endswith(
            "classification_labels.npy"
        ):
            if artifact.file is not None:
                return artifact
    return None


def decode_classification_labels(data: bytes) -> np.ndarray:
    try:
        loaded = np.load(io.BytesIO(data), allow_pickle=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"无法解析分类标签文件: {exc}") from exc
    if isinstance(loaded, np.lib.npyio.NpzFile):
        try:
            arrays = [loaded[name] for name in loaded.files]
        finally:
            loaded.close()
        candidates = [arr for arr in arrays if getattr(arr, "ndim", 0) == 2]
        if not candidates:
            raise ValueError("分类标签文件不包含二维数组")
        labels = candidates[0]
    else:
        labels = loaded
    labels = np.asarray(labels)
    if labels.ndim != 2:
        raise ValueError("分类标签必须是二维数组")
    if labels.size == 0:
        raise ValueError("分类标签数组为空")
    if labels.shape[0] * labels.shape[1] > MAX_CLASSIFICATION_PIXELS:
        raise ValueError("分类图尺寸过大（超过 1 亿像素）")
    return labels


def read_classification_labels(
    artifact: Artifact, store: ObjectStore | None = None
) -> np.ndarray:
    if artifact.file is None:
        raise FileNotFoundError("classification_labels.npy")
    store = store or get_object_store()
    try:
        data = store.read_bytes(
            artifact.file.object_key, max_size=MAX_LABEL_FILE_BYTES
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError("classification_labels.npy") from exc
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, ValueError):
            raise ValueError("分类标签文件过大") from exc
        raise
    return decode_classification_labels(data)


def _as_int_labels(labels: np.ndarray) -> np.ndarray:
    arr = np.asarray(labels)
    if arr.ndim != 2:
        raise ValueError("分类标签必须是二维数组")
    if arr.size == 0:
        raise ValueError("分类标签数组为空")
    if arr.shape[0] * arr.shape[1] > MAX_CLASSIFICATION_PIXELS:
        raise ValueError("分类图尺寸过大（超过 1 亿像素）")
    if np.issubdtype(arr.dtype, np.integer):
        out = arr.astype(np.int64, copy=False)
    elif np.issubdtype(arr.dtype, np.floating):
        cleaned = np.nan_to_num(
            arr.astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0
        )
        out = np.rint(cleaned).astype(np.int64)
    else:
        raise ValueError("分类标签必须是整数数组")
    if int(out.min()) < 0:
        raise ValueError("分类标签不能包含负值")
    return out


def labels_to_geotiff(
    labels: np.ndarray, class_names: list[str] | None = None
) -> bytes:
    """Encode a 2-D classification label map as a compressed-free GeoTIFF."""
    arr = _as_int_labels(labels)
    max_label = int(arr.max())
    if max_label <= 255:
        encoded = arr.astype(np.uint8)
    elif max_label <= 65535:
        encoded = arr.astype(np.uint16)
    else:
        raise ValueError("分类标签最大值超过 uint16 范围")
    class_values = [int(value) for value in np.unique(arr)]
    description = json.dumps(
        {
            "class_names": list(class_names or []),
            "class_values": class_values,
        },
        ensure_ascii=False,
    )
    buffer = io.BytesIO()
    tifffile.imwrite(
        buffer,
        encoded,
        photometric="minisblack",
        description=description,
        metadata=None,
    )
    return buffer.getvalue()


def pixel_spectrum(
    cube: np.ndarray,
    gt: np.ndarray | None,
    x: int,
    y: int,
    max_bands: int = MAX_SPECTRUM_BANDS,
) -> dict[str, Any]:
    cube = np.asarray(cube)
    if cube.ndim != 3:
        raise ValueError("高光谱数据必须是三维数组")
    height, width, total_bands = cube.shape
    if not (0 <= int(y) < height and 0 <= int(x) < width):
        raise ValueError(
            f"坐标 ({x}, {y}) 超出数据范围：宽 {width}，高 {height}"
        )
    band_limit = max(1, int(max_bands))
    values_arr = np.asarray(cube[int(y), int(x), : band_limit], dtype=np.float64).ravel()
    truncated = int(total_bands) > band_limit
    values = [
        float(value) if math.isfinite(float(value)) else None
        for value in values_arr
    ]
    class_id: int | None = None
    if gt is not None:
        gt_arr = np.asarray(gt)
        if gt_arr.ndim == 2 and int(y) < gt_arr.shape[0] and int(x) < gt_arr.shape[1]:
            raw_class = gt_arr[int(y), int(x)]
            try:
                if np.issubdtype(gt_arr.dtype, np.floating):
                    if math.isfinite(float(raw_class)):
                        candidate = int(raw_class)
                    else:
                        candidate = 0
                else:
                    candidate = int(raw_class)
                class_id = candidate if candidate > 0 else None
            except (TypeError, ValueError, OverflowError):
                class_id = None
    return {
        "x": int(x),
        "y": int(y),
        "bands": len(values),
        "class_id": class_id,
        "values": values,
        "truncated": truncated,
    }


def split_map_png(
    height: int,
    width: int,
    train_coords: np.ndarray | None,
    val_coords: np.ndarray | None,
    test_coords: np.ndarray | None,
    max_side: int = MAX_SPLIT_MAP_SIDE,
) -> bytes:
    height = max(1, int(height))
    width = max(1, int(width))
    if height * width > MAX_CLASSIFICATION_PIXELS:
        raise ValueError("划分图尺寸过大（超过 1 亿像素）")
    rgb = np.empty((height, width, 3), dtype=np.uint8)
    rgb[:, :] = UNLABELED_COLOR
    for coords, color in (
        (train_coords, TRAIN_COLOR),
        (val_coords, VAL_COLOR),
        (test_coords, TEST_COLOR),
    ):
        if coords is None:
            continue
        array = np.asarray(coords)
        if array.size == 0 or array.ndim != 2 or array.shape[1] < 2:
            continue
        rows = array[:, 0].astype(np.int64, copy=False)
        cols = array[:, 1].astype(np.int64, copy=False)
        valid = (rows >= 0) & (rows < height) & (cols >= 0) & (cols < width)
        if not valid.any():
            continue
        rgb[rows[valid], cols[valid]] = color
    image = Image.fromarray(rgb, mode="RGB")
    limit = max(1, int(max_side or MAX_SPLIT_MAP_SIDE))
    longest = max(image.size)
    if longest > limit:
        scale = limit / longest
        new_size = (
            max(1, int(round(width * scale))),
            max(1, int(round(height * scale))),
        )
        image = image.resize(new_size, Image.Resampling.NEAREST)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def render_split_map(
    version: DatasetVersion,
    split_data: SplitData,
    max_side: int = MAX_SPLIT_MAP_SIDE,
) -> bytes:
    height = int(getattr(version, "height", 0) or 0)
    width = int(getattr(version, "width", 0) or 0)
    if height <= 0 or width <= 0:
        raise ValueError("数据集版本缺少有效的图像尺寸")
    return split_map_png(
        height,
        width,
        split_data.train_coords,
        split_data.val_coords,
        split_data.test_coords,
        max_side=max_side,
    )
