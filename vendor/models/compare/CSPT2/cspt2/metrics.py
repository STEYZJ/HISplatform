"""Evaluation metrics for the CSPT2 reproduction.

Only the three overall metrics required by the paper's comparison tables are
computed: OA (%), AA (%) and Kappa x 100.  Per-class accuracies are returned
as a convenience but are not part of the deliverable.

Definitions follow the mainline / ``sklearn`` conventions:

* OA = number of correctly classified test pixels / number of test pixels.
* AA = mean of per-class recalls over classes with non-zero test support
  (``sklearn.metrics.balanced_accuracy_score`` semantics; classes absent from
  the test split are skipped instead of being counted as 0).
* Kappa = (p_o - p_e) / (1 - p_e) with the empirical class priors of the
  test split.  Reported as ``kappa * 100`` (kappa x 100 as in the paper).
"""

from __future__ import annotations

from typing import Dict, List

import numpy as np


def confusion_matrix(
    predictions: np.ndarray, targets: np.ndarray, num_classes: int
) -> np.ndarray:
    """K x K confusion matrix, rows = ground truth, columns = prediction."""
    predictions = np.asarray(predictions, dtype=np.int64).reshape(-1)
    targets = np.asarray(targets, dtype=np.int64).reshape(-1)
    num_classes = int(num_classes)
    if predictions.shape[0] != targets.shape[0]:
        raise ValueError(
            f"predictions/targets length mismatch: {predictions.shape[0]} vs {targets.shape[0]}"
        )
    if predictions.size == 0:
        raise ValueError("empty evaluation set")
    if predictions.min() < 0 or predictions.max() >= num_classes:
        raise ValueError(
            f"predicted label out of range [0, {num_classes}): "
            f"min={predictions.min()}, max={predictions.max()}"
        )
    if targets.min() < 0 or targets.max() >= num_classes:
        raise ValueError(
            f"target label out of range [0, {num_classes}): "
            f"min={targets.min()}, max={targets.max()}"
        )
    index = targets * num_classes + predictions
    counts = np.bincount(index, minlength=num_classes * num_classes)
    return counts.reshape(num_classes, num_classes).astype(np.int64)


def metrics_from_confusion(cm: np.ndarray) -> Dict[str, float]:
    """OA / AA / Kappa (x100) from a confusion matrix."""
    cm = np.asarray(cm, dtype=np.float64)
    if cm.ndim != 2 or cm.shape[0] != cm.shape[1]:
        raise ValueError(f"confusion matrix must be square, got {cm.shape}")
    total = float(cm.sum())
    if total <= 0:
        raise ValueError("empty confusion matrix")

    per_class_total = cm.sum(axis=1)
    per_class_correct = np.diag(cm)
    valid = per_class_total > 0

    overall_accuracy = float(per_class_correct.sum() / total) * 100.0
    aas = per_class_correct[valid] / per_class_total[valid]
    average_accuracy = float(aas.mean()) * 100.0

    p_o = float(per_class_correct.sum() / total)
    p_e = float((per_class_total * cm.sum(axis=0)).sum() / (total * total))
    if p_e >= 1.0:
        kappa = 0.0
    else:
        kappa = (p_o - p_e) / (1.0 - p_e)
    kappa_x100 = float(kappa * 100.0)

    per_class_accuracy: List[float] = [
        float(per_class_correct[i] / per_class_total[i] * 100.0) if valid[i] else float("nan")
        for i in range(cm.shape[0])
    ]

    return {
        "OA": overall_accuracy,
        "AA": average_accuracy,
        "Kappa": kappa_x100,
        "num_samples": int(total),
        "num_classes_evaluated": int(valid.sum()),
        "confusion_matrix": cm.astype(np.int64).tolist(),
        "per_class_accuracy": per_class_accuracy,
        "support": [int(v) for v in per_class_total],
    }


def evaluate_predictions(
    predictions: np.ndarray, targets: np.ndarray, num_classes: int
) -> Dict[str, float]:
    return metrics_from_confusion(confusion_matrix(predictions, targets, num_classes))


def summarize_runs(values: List[float]) -> Dict[str, float]:
    """Mean and population standard deviation over repeated runs."""
    array = np.asarray(values, dtype=np.float64)
    if array.size == 0:
        raise ValueError("no values to summarise")
    return {
        "mean": float(array.mean()),
        "std": float(array.std(ddof=0)),
        "min": float(array.min()),
        "max": float(array.max()),
        "n": int(array.size),
    }
