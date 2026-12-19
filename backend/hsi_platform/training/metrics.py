from __future__ import annotations

import numpy as np
from sklearn.metrics import cohen_kappa_score, confusion_matrix, f1_score


def classification_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    class_ids: list[int] | None = None,
) -> dict:
    y_true = np.asarray(y_true).astype(np.int64).ravel()
    y_pred = np.asarray(y_pred).astype(np.int64).ravel()
    if y_true.size == 0:
        return {
            "oa": 0.0,
            "aa": 0.0,
            "kappa": 0.0,
            "per_class_accuracy": {},
            "per_class_f1": {},
            "support": {},
            "confusion_matrix": [],
            "num_samples": 0,
        }
    if class_ids is None:
        class_ids = sorted(set(int(v) for v in np.unique(y_true)) | set(int(v) for v in np.unique(y_pred)))
    labels = class_ids
    cm = confusion_matrix(y_true, y_pred, labels=labels)
    total = int(cm.sum())
    oa = float(np.trace(cm) / total * 100.0) if total else 0.0
    support = cm.sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        per_class = np.divide(
            np.diag(cm), support, out=np.zeros(len(labels), dtype=float), where=support > 0
        )
    # Average accuracy only over classes that actually occur in y_true; classes
    # with zero support must not drag AA down as if they scored 0%.
    present = support > 0
    aa = float(np.mean(per_class[present]) * 100.0) if bool(present.any()) else 0.0
    kappa = float(cohen_kappa_score(y_true, y_pred, labels=labels)) * 100.0
    f1 = f1_score(y_true, y_pred, labels=labels, average=None, zero_division=0)
    return {
        "oa": oa,
        "aa": aa,
        "kappa": kappa,
        "per_class_accuracy": {str(label): float(acc * 100.0) for label, acc in zip(labels, per_class)},
        "per_class_f1": {str(label): float(score * 100.0) for label, score in zip(labels, f1)},
        "support": {str(label): int(count) for label, count in zip(labels, cm.sum(axis=1))},
        "confusion_matrix": cm.astype(int).tolist(),
        "num_samples": total,
        "class_ids": labels,
    }


def aggregate_metrics(rows: list[dict]) -> dict:
    if not rows:
        return {"mean": {}, "std": {}, "min": {}, "max": {}, "count": 0}
    keys = ("oa", "aa", "kappa")
    out = {"mean": {}, "std": {}, "min": {}, "max": {}, "count": len(rows)}
    for key in keys:
        values = np.array([row.get(key, np.nan) for row in rows], dtype=float)
        values = values[np.isfinite(values)]
        if values.size:
            out["mean"][key] = float(values.mean())
            out["std"][key] = float(values.std(ddof=0))
            out["min"][key] = float(values.min())
            out["max"][key] = float(values.max())
    return out
