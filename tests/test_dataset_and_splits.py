from __future__ import annotations

import numpy as np

from hsi_platform.services.dataset_reader import detect_cube_and_gt, load_array_file, dataset_metadata
from hsi_platform.services.splits import (
    build_reference_split,
    build_stratified_fixed_count_split,
    build_stratified_ratio_split,
    split_fingerprint,
    split_npz_bytes,
    load_split_npz_bytes,
)
from hsi_platform.services.preview import rgb_preview, gt_preview


def test_mat_cube_gt_detection(synthetic_dataset):
    loaded = [load_array_file(path) for path in synthetic_dataset.glob("*.mat")]
    detected = detect_cube_and_gt(loaded)
    assert detected.cube is not None
    assert detected.cube.shape == (24, 24, 20)
    assert detected.gt is not None
    assert detected.gt.shape == (24, 24)
    meta = dataset_metadata(detected.cube, detected.gt)
    assert meta["classes"] == 4
    assert meta["labeled_pixels"] > 0


def test_preview_generation(synthetic_dataset):
    loaded = [load_array_file(path) for path in synthetic_dataset.glob("*.mat")]
    detected = detect_cube_and_gt(loaded)
    rgb = rgb_preview(detected.cube)
    gt = gt_preview(detected.gt)
    assert rgb.startswith(b"\x89PNG")
    assert gt.startswith(b"\x89PNG")


def test_split_reproducibility_and_roundtrip():
    gt = np.zeros((32, 32), dtype=np.uint8)
    for class_id in range(1, 5):
        gt[2 + class_id * 4 : 6 + class_id * 4, 3:18] = class_id
    first = build_stratified_fixed_count_split(gt, 5, seed=7, val_ratio=0.2, use_train_as_val=False)
    second = build_stratified_fixed_count_split(gt, 5, seed=7, val_ratio=0.2, use_train_as_val=False)
    assert np.array_equal(first.train_coords, second.train_coords)
    assert first.counts == {"train": 20, "val": 44, "test": 176}
    fingerprint = split_fingerprint(1, first)
    restored = load_split_npz_bytes(split_npz_bytes(first))
    assert split_fingerprint(1, restored) == fingerprint
    assert restored.train_labels.min() == 0
    assert restored.train_labels.max() == 3


def test_ratio_split_covers_all_samples():
    gt = np.ones((10, 10), dtype=np.uint8)
    split = build_stratified_ratio_split(gt, 0.2, seed=1, val_ratio=0.2)
    assert split.counts["train"] == 20
    assert split.counts["train"] + split.counts["val"] + split.counts["test"] == 100

