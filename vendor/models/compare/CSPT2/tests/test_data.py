"""Data tests: Mamba_test reference protocol, patch extraction, augmentation."""

import os
import sys
import unittest

import numpy as np
import scipy.io as sio

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cspt2 import data as D  # noqa: E402

COMMON_HSI_ROOT = "/data2/lzj/lab/对比模型"


def _synthetic_gt(dataset_name, extra_per_class=7):
    """GT whose per-class pixel counts cover the reference protocol quotas."""
    protocol = D.REFERENCE_PROTOCOLS[dataset_name]
    required = [
        int(protocol["train_counts"][i])
        + int(protocol["val_counts"][i])
        + int(protocol["test_counts"][i])
        for i in range(len(protocol["train_counts"]))
    ]
    total = sum(count + extra_per_class for count in required)
    side = int(np.ceil(np.sqrt(total)))
    gt = np.zeros((side, side), dtype=np.int64)
    flat = gt.reshape(-1)
    cursor = 0
    for class_index, count in enumerate(required):
        needed = count + extra_per_class
        flat[cursor:cursor + needed] = class_index + 1
        cursor += needed
    return gt.reshape(side, side)


class TestReferenceProtocolSplits(unittest.TestCase):
    def test_quotas(self):
        for dataset_name in D.REFERENCE_PROTOCOLS:
            gt = _synthetic_gt(dataset_name)
            split = D.build_reference_protocol_split(gt, dataset_name, split_seed=3407)
            protocol = D.REFERENCE_PROTOCOLS[dataset_name]
            for index, stat in enumerate(split.class_stats):
                self.assertEqual(stat["train_count"], int(protocol["train_counts"][index]))
                self.assertEqual(stat["val_count"], int(protocol["val_counts"][index]))
                self.assertEqual(stat["test_count"], int(protocol["test_counts"][index]))
                self.assertEqual(stat["unused_count"], 7)

    def test_disjoint_and_complete(self):
        for dataset_name in D.REFERENCE_PROTOCOLS:
            gt = _synthetic_gt(dataset_name)
            split = D.build_reference_protocol_split(gt, dataset_name, split_seed=7)
            tr = {tuple(row) for row in split.train_coords.tolist()}
            va = {tuple(row) for row in split.val_coords.tolist()}
            te = {tuple(row) for row in split.test_coords.tolist()}
            self.assertFalse(tr & va)
            self.assertFalse(tr & te)
            self.assertFalse(va & te)
            # labels must match the GT under the coordinate
            for name in ("train", "val", "test"):
                coords = getattr(split, f"{name}_coords")
                labels = getattr(split, f"{name}_labels")
                if coords.size == 0:
                    continue
                gt_values = gt[coords[:, 0], coords[:, 1]]
                self.assertTrue(np.array_equal(gt_values - 1, labels))

    def test_replay_is_exact(self):
        gt = _synthetic_gt("Botswana")
        first = D.build_reference_protocol_split(gt, "Botswana", split_seed=123456789)
        second = D.build_reference_protocol_split(gt, "Botswana", split_seed=123456789)
        self.assertTrue(np.array_equal(first.train_coords, second.train_coords))
        self.assertEqual(D.split_fingerprint(first), D.split_fingerprint(second))

    def test_random_seed_mode_draws_different_splits(self):
        gt = _synthetic_gt("Botswana")
        first = D.build_reference_protocol_split(gt, "Botswana", split_seed=None)
        second = D.build_reference_protocol_split(gt, "Botswana", split_seed=None)
        self.assertEqual(first.split_seed_mode, "random")
        self.assertEqual(second.split_seed_mode, "random")
        self.assertNotEqual(first.split_seed, second.split_seed)
        self.assertNotEqual(D.split_fingerprint(first), D.split_fingerprint(second))
        # the recorded entropy must be replayable
        replay = D.build_reference_protocol_split(gt, "Botswana", split_seed=first.split_seed)
        self.assertTrue(np.array_equal(first.train_coords, replay.train_coords))
        self.assertTrue(np.array_equal(first.test_coords, replay.test_coords))

    def test_masks(self):
        gt = _synthetic_gt("KSC")
        split = D.build_reference_protocol_split(gt, "KSC", split_seed=99)
        train_mask, val_mask, test_mask = D.split_to_masks(split, gt.shape)
        self.assertFalse((train_mask & val_mask).any())
        self.assertEqual(int(train_mask.sum()), split.train_count)
        self.assertEqual(int(test_mask.sum()), split.test_count)


@unittest.skipUnless(os.path.isdir(COMMON_HSI_ROOT), "common_hsi workspace not available")
class TestCommonHsiEquivalence(unittest.TestCase):
    """The re-implementation must reproduce common_hsi split arrays exactly."""

    def test_equivalence_on_real_gt(self):
        if COMMON_HSI_ROOT not in sys.path:
            sys.path.insert(0, COMMON_HSI_ROOT)
        from common_hsi.splits import build_reference_protocol_split as reference_build

        for dataset_name, config in D.DATASET_CONFIGS.items():
            label_path = os.path.join(D.DEFAULT_DATA_ROOT, str(config["label"]))
            if not os.path.isfile(label_path):
                self.skipTest(f"missing {label_path}")
            gt = np.asarray(sio.loadmat(label_path)[str(config["label_key"])], dtype=np.int64)
            for seed in (3407, 123456789):
                ours = D.build_reference_protocol_split(gt, dataset_name, split_seed=seed)
                theirs = reference_build(gt, dataset_name, seed)
                for subset in ("train", "val", "test"):
                    self.assertTrue(
                        np.array_equal(
                            getattr(ours, f"{subset}_coords"),
                            np.asarray(getattr(theirs, f"{subset}_coords")),
                        ),
                        msg=f"{dataset_name}/{subset} coords differ for seed {seed}",
                    )
                    self.assertTrue(
                        np.array_equal(
                            getattr(ours, f"{subset}_labels"),
                            np.asarray(getattr(theirs, f"{subset}_labels")),
                        ),
                        msg=f"{dataset_name}/{subset} labels differ for seed {seed}",
                    )


class TestClassValidation(unittest.TestCase):
    def test_contiguous_labels(self):
        gt = np.zeros((10, 10), dtype=np.int64)
        for class_id in range(1, 10):
            gt[class_id, 0] = class_id
        self.assertEqual(D.validate_class_labels(gt, "PaviaU"), 9)

    def test_non_contiguous_labels_raise(self):
        gt = np.zeros((10, 10), dtype=np.int64)
        gt[0, 0], gt[0, 1] = 1, 3
        with self.assertRaises(ValueError):
            D.validate_class_labels(gt, "PaviaU")


class TestPatchExtraction(unittest.TestCase):
    def test_center_patch(self):
        cube = np.arange(6 * 7 * 3, dtype=np.float32).reshape(6, 7, 3)
        extractor = D.PatchExtractor(cube, patch_size=5)
        patch = extractor.extract(2, 3)
        self.assertEqual(patch.shape, (3, 5, 5))
        expected = np.transpose(cube[0:5, 1:6, :], (2, 0, 1))
        self.assertTrue(np.array_equal(patch, expected))

    def test_border_reflect_padding(self):
        cube = np.arange(4 * 4 * 2, dtype=np.float32).reshape(4, 4, 2)
        extractor = D.PatchExtractor(cube, patch_size=3)
        padded_expected = np.pad(cube, ((1, 1), (1, 1), (0, 0)), mode="reflect")
        patch = extractor.extract(0, 0)
        expected = np.transpose(padded_expected[0:3, 0:3, :], (2, 0, 1))
        self.assertTrue(np.array_equal(patch, expected))

    def test_batch_matches_single(self):
        rng = np.random.default_rng(0)
        cube = rng.random((8, 9, 4), dtype=np.float32)
        extractor = D.PatchExtractor(cube, patch_size=5)
        coords = np.array([[0, 0], [3, 4], [7, 8]], dtype=np.int32)
        batch = extractor.extract_batch(coords)
        for index, (row, col) in enumerate(coords):
            self.assertTrue(np.array_equal(batch[index], extractor.extract(int(row), int(col))))


class TestAugmentation(unittest.TestCase):
    def test_eight_unique_transforms(self):
        rng = np.random.default_rng(1)
        patch = rng.random((3, 5, 5), dtype=np.float32)
        transformed = [D._dihedral_transform(patch, index) for index in range(8)]
        self.assertTrue(np.array_equal(transformed[0], patch))
        hashes = {hash(item.tobytes()) for item in transformed}
        self.assertEqual(len(hashes), 8)

    def test_dataset_lengths(self):
        cube = np.random.default_rng(2).random((10, 10, 3), dtype=np.float32)
        extractor = D.PatchExtractor(cube, patch_size=3)
        coords = np.array([[1, 1], [2, 2], [3, 3]], dtype=np.int32)
        labels = np.array([0, 1, 2], dtype=np.int64)
        self.assertEqual(len(D.PatchDataset(extractor, coords, labels, augment=False)), 3)
        self.assertEqual(len(D.PatchDataset(extractor, coords, labels, augment=True)), 24)


class TestNormalization(unittest.TestCase):
    def test_minmax(self):
        cube = np.random.default_rng(3).random((5, 5, 4), dtype=np.float32) * 10.0
        normalized = D.normalize_cube_minmax(cube)
        self.assertAlmostEqual(float(normalized.min()), 0.0, places=5)
        self.assertAlmostEqual(float(normalized.max()), 1.0, places=5)


if __name__ == "__main__":
    unittest.main()
