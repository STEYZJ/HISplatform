from __future__ import annotations

import json

import numpy as np
import pytest

from hsi_platform.services.dataset_reader import (
    align_class_names_to_ids,
    dataset_metadata,
    detect_cube_and_gt,
    load_array_file,
)
from hsi_platform.services.splits import (
    build_explicit_counts_split,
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


def test_ratio_split_honors_explicit_test_ratio():
    gt = np.ones((10, 10), dtype=np.uint8)
    split = build_stratified_ratio_split(gt, 0.1, seed=1, val_ratio=0.1, test_ratio=0.8)
    assert split.counts == {"train": 10, "val": 10, "test": 80}
    assert split.metadata["test_ratio"] == 0.8


def test_explicit_counts_split_per_class():
    gt = np.zeros((10, 10), dtype=np.uint8)
    gt[:5, :] = 1
    gt[5:, :] = 2
    split = build_explicit_counts_split(
        gt,
        {1: 7, 2: 8},
        {1: 2, 2: 1},
        {1: 0, 2: 3},
        seed=3,
    )
    assert split.counts == {"train": 15, "val": 3, "test": 3}
    assert split.metadata["split_mode"] == "manual_counts"
    assert split.train_labels.min() == 0
    assert split.train_labels.max() == 1
    assert np.sum(split.train_labels == 0) == 7
    assert np.sum(split.train_labels == 1) == 8


def test_explicit_counts_split_rejects_overflow():
    gt = np.ones((4, 4), dtype=np.uint8)
    try:
        build_explicit_counts_split(gt, {1: 10}, {1: 10}, {1: 0}, seed=1)
    except ValueError as error:
        assert "> 16" in str(error) or "> 4" in str(error)
    else:
        raise AssertionError("overflow should raise ValueError")



def test_detect_cube_and_gt_rejects_spatial_mismatch(tmp_path):
    from scipy.io import savemat

    cube = np.random.default_rng(0).normal(size=(16, 16, 5)).astype(np.float32)
    gt = np.zeros((8, 8), dtype=np.uint8)
    gt[1:4, 1:4] = 1
    gt[4:7, 4:7] = 2
    savemat(tmp_path / "bad_cube.mat", {"cube": cube})
    savemat(tmp_path / "bad_gt.mat", {"gt": gt})
    loaded = [load_array_file(path) for path in sorted(tmp_path.glob("*.mat"))]
    with pytest.raises(ValueError, match="spatial shape"):
        detect_cube_and_gt(loaded)


def test_ingest_rejects_gt_spatial_mismatch(isolated_platform, tmp_path):
    from scipy.io import savemat
    from sqlalchemy import select

    from hsi_platform.db import get_session_factory
    from hsi_platform.models import Dataset, DatasetVersion
    from hsi_platform.services.dataset_ingest import ingest_dataset_dir

    root = tmp_path / "bad_ingest"
    root.mkdir()
    cube = np.random.default_rng(0).normal(size=(16, 16, 5)).astype(np.float32)
    gt = np.zeros((8, 8), dtype=np.uint8)
    gt[1:3, 1:3] = 1
    gt[4:6, 4:6] = 2
    savemat(root / "cube.mat", {"cube": cube})
    savemat(root / "gt.mat", {"gt": gt})
    session = get_session_factory()()
    try:
        with pytest.raises(ValueError, match="spatial shape"):
            ingest_dataset_dir(session, root, slug="BadShape", name="BadShape")
        session.rollback()
        assert session.scalars(select(DatasetVersion)).all() == []
        assert session.scalars(select(Dataset)).all() == []
    finally:
        session.close()


def test_noncontiguous_gt_ids_map_to_contiguous_internal_labels():
    from hsi_platform.services.splits import load_split_npz_bytes, split_npz_bytes

    gt = np.zeros((12, 12), dtype=np.uint8)
    gt[1:4, 1:6] = 1
    gt[4:7, 1:6] = 2
    gt[7:10, 1:6] = 5
    meta = dataset_metadata(np.zeros((12, 12, 3), dtype=np.float32), gt)
    assert meta["classes"] == 3
    assert meta["class_ids"] == [1, 2, 5]
    assert meta["class_counts"] == {"1": 15, "2": 15, "5": 15}
    sparse_names = align_class_names_to_ids(["A", "B", "C"], meta["class_counts"])
    assert sparse_names[0] == "A" and sparse_names[1] == "B" and sparse_names[4] == "C"
    expected = {1: 0, 2: 1, 5: 2}
    splits = [
        build_stratified_ratio_split(gt, 0.3, seed=1, val_ratio=0.2),
        build_stratified_fixed_count_split(gt, 2, seed=1, val_ratio=0.2, use_train_as_val=False),
        build_explicit_counts_split(
            gt, {1: 2, 2: 2, 5: 2}, {1: 1, 2: 1, 5: 1}, {1: 2, 2: 2, 5: 2}, seed=1
        ),
    ]
    for split in splits:
        for coords, labels in (
            (split.train_coords, split.train_labels),
            (split.val_coords, split.val_labels),
            (split.test_coords, split.test_labels),
        ):
            assert int(labels.min()) >= 0
            assert int(labels.max()) <= 2
            for (row, col), label in zip(coords, labels):
                assert expected[int(gt[row, col])] == int(label)
        assert all(item["class_id"] in expected for item in split.metadata["class_stats"])
        restored = load_split_npz_bytes(split_npz_bytes(split))
        assert restored.train_labels.min() >= 0 and restored.train_labels.max() <= 2


def test_materialized_cache_validates_manifest_sizes_and_hashes(
    isolated_platform, synthetic_dataset
):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.dataset_ingest import ingest_dataset_dir
    from hsi_platform.services.datasets import load_cube_gt, version_dir

    session = get_session_factory()()
    try:
        version = ingest_dataset_dir(session, synthetic_dataset, slug="ToyCache", name="ToyCache")
        session.commit()
        cube, gt, _ = load_cube_gt(session, version)
        assert cube.shape == (24, 24, 20) and gt is not None
        cache = version_dir(version)
        marker = cache / ".materialized.json"
        assert marker.is_file()
        manifest = json.loads(marker.read_text(encoding="utf-8"))
        assert manifest["version_id"] == version.id
        assert all(int(item["size"]) > 0 for item in manifest["files"])
        cube_item = next(
            item for item in version.files if item.role in {"cube", "cube_gt"}
        )
        cube_path = cache / cube_item.relative_path
        original = cube_path.read_bytes()

        # Same manifest but corrupted payload -> recomputed from object storage.
        cube_path.write_bytes(b"corrupted")
        restored_cube, _, _ = load_cube_gt(session, version)
        assert cube_path.read_bytes() == original
        assert np.array_equal(restored_cube, cube)

        # Tampered manifest (wrong hash) + stale file -> manifest and file rebuilt.
        manifest = json.loads(marker.read_text(encoding="utf-8"))
        manifest["files"][0]["sha256"] = "0" * 64
        marker.write_text(json.dumps(manifest), encoding="utf-8")
        cube_path.write_bytes(b"stale-again")
        restored_cube2, _, _ = load_cube_gt(session, version)
        assert cube_path.read_bytes() == original
        assert np.array_equal(restored_cube2, cube)
        repaired = json.loads(marker.read_text(encoding="utf-8"))
        assert repaired["files"][0]["sha256"] != "0" * 64
        assert repaired["version_id"] == version.id
    finally:
        session.close()
