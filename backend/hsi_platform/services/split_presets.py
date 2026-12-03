from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import SplitPreset
from .splits import REFERENCE_PROTOCOLS

BUILTIN_PRESETS = [
    {
        "name": "通用 · 百分比 10% / 10% / 80%",
        "method": "ratio",
        "train_ratio": 0.1,
        "val_ratio": 0.1,
        "test_ratio": 0.8,
    },
    {
        "name": "通用 · 每类 20 / 10 / 剩余",
        "method": "fixed_count",
        "train_count_per_class": 20,
        "val_count_per_class": 10,
    },
    {
        "name": "通用 · 每类 10 / 5 / 剩余",
        "method": "fixed_count",
        "train_count_per_class": 10,
        "val_count_per_class": 5,
    },
]


def ensure_builtin_presets(session: Session) -> None:
    for item in BUILTIN_PRESETS:
        existing = session.scalar(select(SplitPreset).where(SplitPreset.name == item["name"]))
        if existing is None:
            session.add(SplitPreset(
                name=item["name"],
                scope="builtin",
                builtin=True,
                method=item["method"],
                train_ratio=item.get("train_ratio"),
                val_ratio=item.get("val_ratio"),
                test_ratio=item.get("test_ratio"),
                train_count_per_class=item.get("train_count_per_class"),
                val_count_per_class=item.get("val_count_per_class"),
                test_count_per_class=item.get("test_count_per_class"),
            ))
    for dataset_slug in REFERENCE_PROTOCOLS:
        name = f"{dataset_slug} · 参考协议"
        existing = session.scalar(select(SplitPreset).where(SplitPreset.name == name))
        if existing is None:
            session.add(SplitPreset(
                name=name,
                scope="builtin",
                builtin=True,
                method="reference",
                dataset_slug=dataset_slug,
            ))
    session.commit()
