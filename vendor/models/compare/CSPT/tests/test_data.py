import unittest

import numpy as np

from cspt.data import (
    create_loaders,
    default_patch_size,
    prepare_data,
    split_fingerprint,
    validate_class_labels,
)

DATA_ROOT = "/data2/lzj/lab/Mamba_test/dataset"


class CSPTDataTest(unittest.TestCase):
    def test_default_patch_size_depends_on_protocol(self):
        self.assertEqual(default_patch_size("unified"), 13)
        self.assertEqual(default_patch_size("paper"), 15)

    def test_unified_protocol_can_prepare_limited_botswana_loaders(self):
        prepared = prepare_data(
            dataset="Botswana",
            protocol="unified",
            split_mode="reference_protocol",
            data_root=DATA_ROOT,
            seed=3407,
            patch_size=13,
            max_train_samples=8,
            max_val_samples=8,
            max_test_samples=16,
        )
        self.assertEqual(prepared.cube.shape[-1], prepared.in_channels)
        self.assertEqual(prepared.num_classes, 14)
        self.assertEqual(len(prepared.split.train_labels), 8)
        train_loader, val_loader, test_loader = create_loaders(prepared, batch_size=4, eval_batch_size=8, num_workers=0)
        patches, labels = next(iter(test_loader))
        self.assertEqual(tuple(patches.shape[1:]), (prepared.in_channels, 13, 13))
        self.assertEqual(labels.ndim, 1)
        self.assertIsNotNone(val_loader)

    def test_paper_protocol_can_prepare_limited_indian_pines_loaders(self):
        prepared = prepare_data(
            dataset="Indian_pines",
            protocol="paper",
            split_mode="auto",
            data_root=DATA_ROOT,
            seed=3407,
            patch_size=15,
            max_train_samples=8,
            max_val_samples=8,
            max_test_samples=16,
        )
        self.assertEqual(prepared.in_channels, 200)
        self.assertEqual(prepared.num_classes, 16)
        _, val_loader, _ = create_loaders(prepared, batch_size=4, eval_batch_size=8, num_workers=0)
        patches, labels = next(iter(val_loader))
        self.assertEqual(tuple(patches.shape[1:]), (200, 15, 15))
        self.assertEqual(labels.ndim, 1)

    def test_paper_protocol_uses_paper_split_counts(self):
        prepared = prepare_data(
            dataset="Indian_pines",
            protocol="paper",
            split_mode="auto",
            data_root=DATA_ROOT,
            seed=3407,
            patch_size=15,
        )
        stats = {item["class_id"]: item for item in prepared.split.metadata["class_stats"]}
        for class_id in sorted(int(value) for value in np.unique(prepared.gt) if int(value) > 0):
            total_count = int((prepared.gt == class_id).sum())
            requested_val_count = int(np.floor(total_count * 0.05 + 0.5))
            expected_val_count = min(requested_val_count, total_count - 20)
            expected_test_count = total_count - 20 - expected_val_count
            self.assertEqual(stats[class_id]["train_count"], 20)
            self.assertEqual(stats[class_id]["val_count"], expected_val_count)
            self.assertEqual(stats[class_id]["test_count"], expected_test_count)
        self.assertEqual(prepared.split.metadata["val_ratio"], 0.05)
        self.assertEqual(prepared.split.metadata["test_scope"], "remaining_labeled_pixels")

    def test_reference_protocol_variation_is_pure_seed_function(self):
        kwargs = dict(
            dataset="Botswana",
            protocol="unified",
            split_mode="reference_protocol",
            data_root=DATA_ROOT,
            patch_size=13,
            max_test_samples=64,
        )
        first = prepare_data(seed=111, **kwargs)
        second = prepare_data(seed=111, **kwargs)
        third = prepare_data(seed=222, **kwargs)
        self.assertTrue(np.array_equal(first.split.test_coords, second.split.test_coords))
        self.assertEqual(split_fingerprint(first.split), split_fingerprint(second.split))
        self.assertFalse(np.array_equal(first.split.test_coords, third.split.test_coords))
        self.assertNotEqual(split_fingerprint(first.split), split_fingerprint(third.split))

    def test_paviau_reference_split_has_no_validation_and_no_silent_train_fallback(self):
        prepared = prepare_data(
            dataset="PaviaU",
            protocol="unified",
            split_mode="reference_protocol",
            data_root=DATA_ROOT,
            seed=3407,
            patch_size=13,
            max_train_samples=8,
            max_test_samples=16,
        )
        self.assertEqual(int(prepared.split.val_labels.size), 0)
        _, val_loader, _ = create_loaders(prepared, batch_size=4, eval_batch_size=8, num_workers=0)
        self.assertIsNone(val_loader)
        # Debug-only legacy fallback is still available explicitly.
        _, fallback_loader, _ = create_loaders(
            prepared, batch_size=4, eval_batch_size=8, num_workers=0, allow_train_as_val=True
        )
        self.assertIsNotNone(fallback_loader)

    def test_validate_class_labels_rejects_missing_classes(self):
        good = np.zeros((4, 4), dtype=np.int64)
        good[0, :3] = [1, 2, 3]
        good[1, :2] = [1, 2]
        good[2, :2] = [1, 3]
        good[3, :2] = [2, 3]
        self.assertEqual(validate_class_labels(good), 3)
        bad = good.copy()
        bad[bad == 3] = 4  # class 3 disappears, labels become {1, 2, 4}
        with self.assertRaises(ValueError):
            validate_class_labels(bad)
        with self.assertRaises(ValueError):
            validate_class_labels(np.zeros((3, 3), dtype=np.int64))


if __name__ == "__main__":
    unittest.main()
