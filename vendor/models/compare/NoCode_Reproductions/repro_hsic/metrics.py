from typing import Dict

import numpy as np


def confusion_matrix(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> np.ndarray:
    matrix = np.zeros((num_classes, num_classes), dtype=np.int64)
    for target, prediction in zip(targets, predictions):
        if 0 <= int(target) < num_classes and 0 <= int(prediction) < num_classes:
            matrix[int(target), int(prediction)] += 1
    return matrix


def compute_metrics(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> Dict[str, object]:
    matrix = confusion_matrix(targets, predictions, num_classes)
    total = int(matrix.sum())
    correct = int(np.trace(matrix))
    oa = 100.0 * correct / max(total, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        per_class = np.divide(
            np.diag(matrix),
            matrix.sum(axis=1),
            out=np.zeros(num_classes, dtype=np.float64),
            where=matrix.sum(axis=1) > 0,
        )
    per_class = np.nan_to_num(per_class, nan=0.0)
    aa = 100.0 * float(per_class.mean())
    row_marginals = matrix.sum(axis=1)
    col_marginals = matrix.sum(axis=0)
    pe = float((row_marginals * col_marginals).sum()) / float(max(total * total, 1))
    po = float(correct) / float(max(total, 1))
    kappa = 100.0 * (po - pe) / max(1.0 - pe, 1e-12)
    return {
        "oa": float(oa),
        "aa": float(aa),
        "kappa": float(kappa),
        "confusion_matrix": matrix.tolist(),
        "per_class_accuracy": (per_class * 100.0).tolist(),
    }
