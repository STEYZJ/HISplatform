from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

import numpy as np
from PIL import Image


def _default_palette(num_classes: int) -> np.ndarray:
    palette = np.zeros((num_classes + 1, 3), dtype=np.uint8)
    for class_id in range(1, num_classes + 1):
        hue = (class_id * 37) % 360
        chroma = 0.75
        value = 0.92
        sector = hue / 60.0
        x = chroma * (1.0 - abs(sector % 2.0 - 1.0))
        if sector < 1:
            rgb = (chroma, x, 0.0)
        elif sector < 2:
            rgb = (x, chroma, 0.0)
        elif sector < 3:
            rgb = (0.0, chroma, x)
        elif sector < 4:
            rgb = (0.0, x, chroma)
        elif sector < 5:
            rgb = (x, 0.0, chroma)
        else:
            rgb = (chroma, 0.0, x)
        m = value - chroma
        palette[class_id] = np.asarray([(channel + m) * 255 for channel in rgb], dtype=np.uint8)
    return palette


def labels_to_color(labels: np.ndarray, num_classes: int, palette: Optional[np.ndarray] = None) -> np.ndarray:
    labels = np.asarray(labels)
    if labels.ndim != 2:
        raise ValueError(f"labels must be 2D, got shape={labels.shape}")
    palette_arr = _default_palette(num_classes) if palette is None else np.asarray(palette, dtype=np.uint8)
    if palette_arr.shape[0] <= num_classes or palette_arr.shape[1] != 3:
        raise ValueError(f"palette must have shape at least ({num_classes + 1}, 3), got {palette_arr.shape}")
    labels_clipped = np.clip(labels.astype(np.int64), 0, num_classes)
    return palette_arr[labels_clipped]


def build_prediction_label_map(
    gt: np.ndarray,
    predictions: np.ndarray,
    coords: np.ndarray,
    num_classes: int,
    predictions_zero_based: bool = True,
) -> np.ndarray:
    gt_arr = np.asarray(gt)
    pred_arr = np.asarray(predictions).reshape(-1).astype(np.int64)
    coord_arr = np.asarray(coords).astype(np.int64)
    if gt_arr.ndim != 2:
        raise ValueError(f"gt must be 2D, got shape={gt_arr.shape}")
    if coord_arr.ndim != 2 or coord_arr.shape[1] != 2:
        raise ValueError(f"coords must have shape (N, 2), got {coord_arr.shape}")
    if pred_arr.shape[0] != coord_arr.shape[0]:
        raise ValueError(f"predictions length {pred_arr.shape[0]} does not match coords length {coord_arr.shape[0]}")
    if coord_arr.size:
        if np.any(coord_arr[:, 0] < 0) or np.any(coord_arr[:, 0] >= gt_arr.shape[0]):
            raise ValueError("prediction row coordinates fall outside GT shape")
        if np.any(coord_arr[:, 1] < 0) or np.any(coord_arr[:, 1] >= gt_arr.shape[1]):
            raise ValueError("prediction column coordinates fall outside GT shape")
    labels = pred_arr + 1 if predictions_zero_based else pred_arr
    if labels.size and (labels.min() < 1 or labels.max() > int(num_classes)):
        raise ValueError(f"prediction labels must be in 1..{num_classes}, got min={labels.min()} max={labels.max()}")
    out = np.zeros(gt_arr.shape, dtype=np.int16)
    if coord_arr.size:
        out[coord_arr[:, 0], coord_arr[:, 1]] = labels.astype(np.int16)
    out[gt_arr <= 0] = 0
    return out


def validate_prediction_label_map(gt: np.ndarray, labels: np.ndarray, num_classes: int) -> None:
    gt_arr = np.asarray(gt)
    labels_arr = np.asarray(labels)
    if labels_arr.shape != gt_arr.shape:
        raise ValueError(f"prediction label shape {labels_arr.shape} does not match GT shape {gt_arr.shape}")
    if labels_arr.size and (labels_arr.min() < 0 or labels_arr.max() > int(num_classes)):
        raise ValueError(f"prediction labels must be in 0..{num_classes}, got min={labels_arr.min()} max={labels_arr.max()}")
    if np.any(labels_arr[gt_arr <= 0] != 0):
        raise ValueError("prediction label map must keep GT background pixels at 0")


def save_prediction_outputs(
    output_dir: Union[str, Path],
    dataset: str,
    model: str,
    gt: np.ndarray,
    predictions: np.ndarray,
    coords: np.ndarray,
    num_classes: int,
    metadata: Optional[Mapping[str, Any]] = None,
    predictions_zero_based: bool = True,
    palette: Optional[np.ndarray] = None,
) -> Dict[str, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    labels = build_prediction_label_map(
        gt=gt,
        predictions=predictions,
        coords=coords,
        num_classes=num_classes,
        predictions_zero_based=predictions_zero_based,
    )
    validate_prediction_label_map(gt, labels, num_classes)

    labels_path = output_path / "prediction_labels.npy"
    metadata_path = output_path / "prediction_metadata.json"
    color_path = output_path / "prediction_color.png"
    np.save(labels_path, labels)
    Image.fromarray(labels_to_color(labels, num_classes, palette=palette)).save(color_path)

    metadata_out: Dict[str, Any] = {
        "dataset": dataset,
        "model": model,
        "gt_shape": [int(gt.shape[0]), int(gt.shape[1])],
        "num_classes": int(num_classes),
        "prediction_labels": str(labels_path),
        "prediction_color": str(color_path),
        "non_background_predictions": int(np.count_nonzero(labels)),
        "gt_labeled_pixels": int(np.count_nonzero(np.asarray(gt) > 0)),
        "predictions_zero_based": bool(predictions_zero_based),
    }
    if metadata:
        metadata_out.update(dict(metadata))
    metadata_path.write_text(json.dumps(metadata_out, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"labels": labels_path, "metadata": metadata_path, "color": color_path}
