"""Metric tests: OA / AA / Kappa definitions used for the paper tables."""

import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cspt2.metrics import (  # noqa: E402
    confusion_matrix,
    evaluate_predictions,
    metrics_from_confusion,
    summarize_runs,
)


class TestMetrics(unittest.TestCase):
    def test_handcomputed_example(self):
        # 3 classes, 6 samples:
        # class 0: 2/2 correct, class 1: 1/2 correct, class 2: 1/2 correct
        targets = np.array([0, 0, 1, 1, 2, 2])
        predictions = np.array([0, 0, 1, 0, 2, 1])
        result = evaluate_predictions(predictions, targets, 3)
        self.assertAlmostEqual(result["OA"], 4 / 6 * 100.0, places=6)
        self.assertAlmostEqual(result["AA"], (1.0 + 0.5 + 0.5) / 3 * 100.0, places=6)
        self.assertEqual(result["num_samples"], 6)
        self.assertEqual(result["support"], [2, 2, 2])

    def test_kappa_matches_sklearn(self):
        try:
            from sklearn.metrics import cohen_kappa_score
        except ImportError:  # pragma: no cover
            self.skipTest("sklearn not installed")
        rng = np.random.default_rng(0)
        for _ in range(5):
            targets = rng.integers(0, 4, size=200)
            predictions = rng.integers(0, 4, size=200)
            result = evaluate_predictions(predictions, targets, 4)
            expected = cohen_kappa_score(targets, predictions) * 100.0
            self.assertAlmostEqual(result["Kappa"], expected, places=6)

    def test_aa_ignores_absent_classes(self):
        # class 2 never appears in the test set -> AA averages 2 classes only
        targets = np.array([0, 0, 1, 1])
        predictions = np.array([0, 0, 1, 0])
        result = evaluate_predictions(predictions, targets, 3)
        self.assertAlmostEqual(result["AA"], (1.0 + 0.5) / 2 * 100.0, places=6)
        self.assertEqual(result["num_classes_evaluated"], 2)

    def test_confusion_matrix_layout(self):
        targets = np.array([0, 0, 1, 1])
        predictions = np.array([0, 1, 1, 1])
        cm = confusion_matrix(predictions, targets, 2)
        self.assertEqual(cm.tolist(), [[1, 1], [0, 2]])

    def test_out_of_range_raises(self):
        with self.assertRaises(ValueError):
            confusion_matrix(np.array([0, 3]), np.array([0, 1]), 2)

    def test_summarize_runs(self):
        stats = summarize_runs([1.0, 2.0, 3.0])
        self.assertAlmostEqual(stats["mean"], 2.0)
        self.assertAlmostEqual(stats["std"], np.std([1.0, 2.0, 3.0]))
        self.assertEqual(stats["n"], 3)


if __name__ == "__main__":
    unittest.main()
