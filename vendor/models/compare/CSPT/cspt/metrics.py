from typing import Dict, List

import numpy as np


def confusion_matrix(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> np.ndarray:
    """Build a ``num_classes x num_classes`` confusion matrix.

    Out-of-range targets/predictions raise instead of being silently dropped:
    silently dropping samples changes the denominator and can inflate OA.
    """
    targets = np.asarray(targets, dtype=np.int64).reshape(-1)
    predictions = np.asarray(predictions, dtype=np.int64).reshape(-1)
    if targets.shape[0] != predictions.shape[0]:
        raise ValueError(f"targets/predictions length mismatch: {targets.shape[0]} vs {predictions.shape[0]}")
    if targets.size and (targets.min() < 0 or targets.max() >= num_classes):
        raise ValueError(f"targets out of range [0, {num_classes}): min={int(targets.min())}, max={int(targets.max())}")
    if predictions.size and (predictions.min() < 0 or predictions.max() >= num_classes):
        raise ValueError(
            f"predictions out of range [0, {num_classes}): min={int(predictions.min())}, max={int(predictions.max())}"
        )
    matrix = np.zeros((num_classes, num_classes), dtype=np.int64)
    np.add.at(matrix, (targets, predictions), 1)
    return matrix


def compute_metrics(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> Dict[str, object]:
    """OA / AA (balanced accuracy) / Kappa plus per-class accuracy and support.

    AA averages per-class recall over the classes that actually occur in
    ``targets`` (support > 0), matching ``sklearn.metrics.balanced_accuracy_score``
    and the metric implementation used by the main model.  Classes absent from
    the evaluation set are reported with accuracy 0 and support 0 but do not
    drag AA down.
    """
    matrix = confusion_matrix(targets, predictions, num_classes)
    total = int(matrix.sum())
    if total <= 0:
        raise ValueError("Cannot compute metrics on an empty evaluation set.")
    correct = int(np.trace(matrix))
    oa = 100.0 * correct / total
    support = matrix.sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        per_class = np.divide(
            np.diag(matrix),
            support,
            out=np.zeros(num_classes, dtype=np.float64),
            where=support > 0,
        )
    per_class = np.nan_to_num(per_class, nan=0.0)
    evaluated = support > 0
    aa = 100.0 * float(per_class[evaluated].mean()) if evaluated.any() else 0.0
    col_marginals = matrix.sum(axis=0)
    pe = float((support * col_marginals).sum()) / float(total * total)
    po = float(correct) / float(total)
    kappa = 100.0 * (po - pe) / max(1.0 - pe, 1e-12)
    return {
        "oa": float(oa),
        "aa": float(aa),
        "kappa": float(kappa),
        "confusion_matrix": matrix.tolist(),
        "per_class_accuracy": (per_class * 100.0).tolist(),
        "support": [int(value) for value in support.tolist()],
        "num_classes_evaluated": int(evaluated.sum()),
        "num_samples": total,
    }


__all__: List[str] = ["confusion_matrix", "compute_metrics"]
