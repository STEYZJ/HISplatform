from __future__ import annotations

import io

import numpy as np
from PIL import Image

PALETTE: list[tuple[int, int, int]] = [
    (31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40),
    (148, 103, 189), (140, 86, 75), (227, 119, 194), (127, 127, 127),
    (188, 189, 34), (23, 190, 207), (174, 199, 232), (255, 187, 120),
    (152, 223, 138), (255, 152, 150), (197, 176, 213), (196, 156, 148),
    (247, 182, 210), (199, 199, 199), (219, 219, 141), (158, 218, 229),
    (66, 146, 198), (245, 133, 24), (0, 128, 128), (176, 0, 38),
    (106, 61, 154), (120, 70, 20), (200, 80, 160), (90, 90, 90),
    (160, 160, 20), (0, 160, 180),
]


def _stretch(band: np.ndarray) -> np.ndarray:
    band = np.asarray(band, dtype=np.float32)
    finite = band[np.isfinite(band)]
    if finite.size == 0:
        return np.zeros_like(band, dtype=np.uint8)
    low, high = np.percentile(finite, [2, 98])
    if high <= low:
        high = low + 1e-6
    out = np.clip((band - low) / (high - low), 0, 1)
    return (out * 255).astype(np.uint8)


def rgb_preview(cube: np.ndarray) -> bytes:
    h, w, b = cube.shape
    if b >= 3:
        candidates = [int(b * 0.65), int(b * 0.45), int(b * 0.25)]
        candidates = [max(0, min(b - 1, c)) for c in candidates]
        rgb = np.stack([_stretch(cube[:, :, c]) for c in candidates], axis=-1)
    else:
        gray = _stretch(cube[:, :, 0] if b else np.zeros((h, w), dtype=np.float32))
        rgb = np.stack([gray, gray, gray], axis=-1)
    image = Image.fromarray(rgb, mode="RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def gt_preview(gt: np.ndarray, class_count: int | None = None) -> bytes:
    gt = np.asarray(gt)
    h, w = gt.shape[:2]
    rgb = np.full((h, w, 3), 255, dtype=np.uint8)
    labels = np.unique(gt)
    labels = [int(v) for v in labels if int(v) > 0 and np.isfinite(v)]
    for idx, label in enumerate(sorted(labels)):
        mask = gt == label
        rgb[mask] = PALETTE[idx % len(PALETTE)]
    image = Image.fromarray(rgb, mode="RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def classification_map_png(labels: np.ndarray, background: int = 0) -> bytes:
    labels = np.asarray(labels)
    h, w = labels.shape[:2]
    rgb = np.full((h, w, 3), 255, dtype=np.uint8)
    for idx, label in enumerate(sorted(int(v) for v in np.unique(labels) if int(v) != background)):
        rgb[labels == label] = PALETTE[(label - 1) % len(PALETTE)]
    image = Image.fromarray(rgb, mode="RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def confusion_matrix_png(matrix: np.ndarray, class_names: list[str] | None = None) -> bytes:
    matrix = np.asarray(matrix, dtype=np.float32)
    if matrix.size == 0:
        matrix = np.zeros((1, 1), dtype=np.float32)
    row_sums = matrix.sum(axis=1, keepdims=True)
    normalized = np.divide(matrix, row_sums, out=np.zeros_like(matrix), where=row_sums > 0)
    # A compact blue heatmap, no matplotlib required.
    rgb = np.zeros((*normalized.shape, 3), dtype=np.uint8)
    rgb[..., 0] = (255 * (1 - normalized)).astype(np.uint8)
    rgb[..., 1] = (255 * (1 - normalized * 0.6)).astype(np.uint8)
    rgb[..., 2] = 255
    scale = max(1, int(720 / max(normalized.shape)))
    image = Image.fromarray(rgb, mode="RGB").resize(
        (normalized.shape[1] * scale, normalized.shape[0] * scale), Image.Resampling.NEAREST
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
