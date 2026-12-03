import unittest

import numpy as np

from cspt.metrics import compute_metrics, confusion_matrix


class CSPTMetricsTest(unittest.TestCase):
    def test_perfect_prediction(self):
        targets = np.array([0, 0, 1, 1, 2, 2])
        predictions = targets.copy()
        metrics = compute_metrics(targets, predictions, num_classes=3)
        self.assertAlmostEqual(metrics["oa"], 100.0)
        self.assertAlmostEqual(metrics["aa"], 100.0)
        self.assertAlmostEqual(metrics["kappa"], 100.0)
        self.assertEqual(metrics["support"], [2, 2, 2])
        self.assertEqual(metrics["num_classes_evaluated"], 3)

    def test_aa_ignores_classes_with_zero_support(self):
        targets = np.array([0, 0, 1, 1])
        predictions = targets.copy()
        metrics = compute_metrics(targets, predictions, num_classes=3)
        self.assertAlmostEqual(metrics["oa"], 100.0)
        # Class 2 never appears in targets: it must not drag AA down.
        self.assertAlmostEqual(metrics["aa"], 100.0)
        self.assertEqual(metrics["support"], [2, 2, 0])
        self.assertEqual(metrics["num_classes_evaluated"], 2)
        self.assertAlmostEqual(metrics["per_class_accuracy"][2], 0.0)

    def test_known_confusion_metrics(self):
        targets = np.array([0, 1, 1, 2])
        predictions = np.array([0, 1, 2, 1])
        metrics = compute_metrics(targets, predictions, num_classes=3)
        self.assertAlmostEqual(metrics["oa"], 50.0)
        # per-class recall = 1.0, 0.5, 0.0 -> AA = 50.0
        self.assertAlmostEqual(metrics["aa"], 50.0)
        # po=0.5, pe=(1+4+1)/16=0.375 -> kappa=20.0
        self.assertAlmostEqual(metrics["kappa"], 20.0, places=6)
        self.assertEqual(metrics["num_samples"], 4)

    def test_confusion_matrix_counts(self):
        matrix = confusion_matrix(np.array([0, 1, 2, 2]), np.array([0, 2, 2, 2]), num_classes=3)
        expected = np.array([[1, 0, 0], [0, 0, 1], [0, 0, 2]], dtype=np.int64)
        self.assertTrue(np.array_equal(matrix, expected))

    def test_out_of_range_labels_raise_instead_of_silently_dropping(self):
        with self.assertRaises(ValueError):
            confusion_matrix(np.array([0, 1]), np.array([0, 5]), num_classes=3)
        with self.assertRaises(ValueError):
            confusion_matrix(np.array([0, 3]), np.array([0, 1]), num_classes=3)
        with self.assertRaises(ValueError):
            compute_metrics(np.array([0, 1]), np.array([0, 7]), num_classes=3)

    def test_empty_input_raises(self):
        with self.assertRaises(ValueError):
            compute_metrics(np.array([], dtype=np.int64), np.array([], dtype=np.int64), num_classes=3)


if __name__ == "__main__":
    unittest.main()
