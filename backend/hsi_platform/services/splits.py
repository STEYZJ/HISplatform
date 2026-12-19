from __future__ import annotations

import hashlib
import io
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import PROJECT_ROOT
from ..models import DatasetVersion, Split
from ..utils import read_json
from .datasets import load_cube_gt, load_mask_array, find_split_mask
from .dataset_reader import class_ids_from_counts, class_index_map
from .files import register_stored
from .records import set_split_metadata
from .object_store import ObjectStore, get_object_store

REFERENCE_FILE = PROJECT_ROOT / "backend" / "hsi_platform" / "data" / "reference_protocols.json"
_REFERENCE = read_json(REFERENCE_FILE, {}) or {}
REFERENCE_PROTOCOLS: dict = _REFERENCE.get("protocols", {})
DATASET_COMPARE_PROFILES: dict = _REFERENCE.get("profiles", {})

DATASET_ALIASES = {
    "botswana": "Botswana",
    "ksc": "KSC",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "pavia-university": "PaviaU",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "longkou": "WHU-Hi-LongKou",
}


@dataclass
class SplitData:
    train_coords: np.ndarray
    train_labels: np.ndarray
    val_coords: np.ndarray
    val_labels: np.ndarray
    test_coords: np.ndarray
    test_labels: np.ndarray
    metadata: dict = field(default_factory=dict)

    @property
    def counts(self) -> dict:
        return {
            "train": int(len(self.train_labels)),
            "val": int(len(self.val_labels)),
            "test": int(len(self.test_labels)),
        }


def empty_coords() -> np.ndarray:
    return np.empty((0, 2), dtype=np.int32)


def empty_labels() -> np.ndarray:
    return np.empty((0,), dtype=np.int64)


def normalize_reference_name(dataset_slug: str) -> str:
    key = dataset_slug.strip().lower().replace("_", "-")
    if key in DATASET_ALIASES:
        return DATASET_ALIASES[key]
    for name in REFERENCE_PROTOCOLS:
        if name.lower().replace("_", "-") == key:
            return name
    return dataset_slug


def _round_half_up(value: float) -> int:
    return int(np.floor(float(value) + 0.5))


def build_reference_split(gt: np.ndarray, dataset_slug: str, seed: int) -> SplitData:
    name = normalize_reference_name(dataset_slug)
    if name not in REFERENCE_PROTOCOLS:
        raise ValueError(f"No reference protocol for {dataset_slug}")
    protocol = REFERENCE_PROTOCOLS[name]
    train_counts = {int(k): v for k, v in (protocol.get("train_counts") or {}).items()}
    val_counts = {int(k): v for k, v in (protocol.get("val_counts") or {}).items()}
    test_counts = {int(k): v for k, v in (protocol.get("test_counts") or {}).items()}
    rng = np.random.default_rng(seed)
    class_ids = sorted(int(v) for v in np.unique(gt) if int(v) > 0)
    label_map = class_index_map(class_ids)
    train_coords_list, val_coords_list, test_coords_list = [], [], []
    train_labels_list, val_labels_list, test_labels_list = [], [], []
    class_stats = []

    for class_id in class_ids:
        positions = np.column_stack(np.where(gt == class_id))
        total = int(positions.shape[0])
        train_count = int(train_counts.get(class_id, 0))
        val_count = int(val_counts.get(class_id, 0))
        test_spec = test_counts or None
        if train_count <= 0:
            raise ValueError(f"Reference protocol gives 0 train samples for class {class_id}")
        if test_spec is None:
            test_count = total - train_count - val_count
        else:
            test_count = int(test_spec.get(class_id, total - train_count - val_count))
        if train_count + val_count + test_count > total:
            raise ValueError(
                f"Reference protocol exceeds class {class_id}: {train_count}+{val_count}+{test_count} > {total}"
            )
        shuffled = positions[rng.permutation(total)]
        train = shuffled[:train_count]
        val = shuffled[train_count : train_count + val_count]
        test = shuffled[train_count + val_count : train_count + val_count + test_count]
        label = label_map[class_id]
        train_coords_list.append(train.astype(np.int32, copy=False))
        train_labels_list.append(np.full(len(train), label, dtype=np.int64))
        if len(val):
            val_coords_list.append(val.astype(np.int32, copy=False))
            val_labels_list.append(np.full(len(val), label, dtype=np.int64))
        if len(test):
            test_coords_list.append(test.astype(np.int32, copy=False))
            test_labels_list.append(np.full(len(test), label, dtype=np.int64))
        class_stats.append(
            {
                "class_id": class_id,
                "total_count": total,
                "train_count": int(len(train)),
                "val_count": int(len(val)),
                "test_count": int(len(test)),
            }
        )

    metadata = {
        "dataset": name,
        "split_mode": "reference_protocol",
        "reference": protocol.get("reference", ""),
        "val_source": "reference" if val_coords_list else "none",
        "class_stats": class_stats,
    }
    return SplitData(
        np.concatenate(train_coords_list) if train_coords_list else empty_coords(),
        np.concatenate(train_labels_list) if train_labels_list else empty_labels(),
        np.concatenate(val_coords_list) if val_coords_list else empty_coords(),
        np.concatenate(val_labels_list) if val_labels_list else empty_labels(),
        np.concatenate(test_coords_list) if test_coords_list else empty_coords(),
        np.concatenate(test_labels_list) if test_labels_list else empty_labels(),
        metadata,
    )


def allocate_validation_counts(pool_counts: list[int], val_ratio: float) -> list[int]:
    if val_ratio <= 0:
        return [0 for _ in pool_counts]
    pool = [max(0, int(c)) for c in pool_counts]
    total = int(sum(pool))
    if total <= 1:
        return [0 for _ in pool]
    target = max(1, min(int(round(total * val_ratio)), total - 1))
    raw = [c * val_ratio for c in pool]
    counts = [min(c, int(np.floor(r))) for c, r in zip(pool, raw)]
    remaining = target - sum(counts)
    order = sorted(range(len(pool)), key=lambda i: (raw[i] - counts[i], pool[i]), reverse=True)
    for idx in order:
        if remaining <= 0:
            break
        if counts[idx] < pool[idx]:
            counts[idx] += 1
            remaining -= 1
    return [int(c) for c in counts]


def build_stratified_fixed_count_split(
    gt: np.ndarray,
    train_count_per_class: int,
    seed: int,
    val_ratio: float = 0.0,
    use_train_as_val: bool = True,
    dataset_name: str = "",
) -> SplitData:
    if train_count_per_class <= 0:
        raise ValueError("train_count_per_class must be positive")
    rng = np.random.default_rng(seed)
    class_ids = sorted(int(v) for v in np.unique(gt) if int(v) > 0)
    label_map = class_index_map(class_ids)
    positions_by_class: dict[int, np.ndarray] = {}
    pools: list[int] = []
    for class_id in class_ids:
        positions = np.column_stack(np.where(gt == class_id))
        if len(positions) < train_count_per_class:
            raise ValueError(
                f"class {class_id} has {len(positions)} pixels, less than {train_count_per_class}"
            )
        positions_by_class[class_id] = positions
        pools.append(len(positions) - train_count_per_class)
    val_counts = allocate_validation_counts(pools, val_ratio)

    train_c, val_c, test_c = [], [], []
    train_l, val_l, test_l = [], [], []
    class_stats = []
    for idx, class_id in enumerate(class_ids):
        positions = positions_by_class[class_id]
        shuffled = positions[rng.permutation(len(positions))]
        train = shuffled[:train_count_per_class]
        remaining = shuffled[train_count_per_class:]
        vc = int(val_counts[idx])
        vc = min(vc, max(0, len(remaining) - 1))
        val = remaining[:vc]
        test = remaining[vc:]
        label = label_map[class_id]
        train_c.append(train.astype(np.int32, copy=False))
        train_l.append(np.full(len(train), label, dtype=np.int64))
        if len(val):
            val_c.append(val.astype(np.int32, copy=False))
            val_l.append(np.full(len(val), label, dtype=np.int64))
        if len(test):
            test_c.append(test.astype(np.int32, copy=False))
            test_l.append(np.full(len(test), label, dtype=np.int64))
        class_stats.append(
            {
                "class_id": class_id,
                "total_count": int(len(positions)),
                "train_count": int(len(train)),
                "val_count": int(len(val)),
                "test_count": int(len(test)),
            }
        )

    train_coords = np.concatenate(train_c) if train_c else empty_coords()
    train_labels = np.concatenate(train_l) if train_l else empty_labels()
    val_coords = np.concatenate(val_c) if val_c else empty_coords()
    val_labels = np.concatenate(val_l) if val_l else empty_labels()
    test_coords = np.concatenate(test_c) if test_c else empty_coords()
    test_labels = np.concatenate(test_l) if test_l else empty_labels()
    if len(val_labels) == 0 and use_train_as_val:
        val_coords, val_labels = train_coords.copy(), train_labels.copy()
    metadata = {
        "dataset": dataset_name,
        "split_mode": "stratified_fixed_count",
        "train_count_per_class": int(train_count_per_class),
        "val_ratio": float(val_ratio),
        "val_source": "val_ratio" if len(val_c) else ("train" if use_train_as_val else "none"),
        "class_stats": class_stats,
    }
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels, metadata)


def build_stratified_ratio_split(
    gt: np.ndarray,
    train_ratio: float,
    seed: int,
    val_ratio: float = 0.1,
    test_ratio: float | None = None,
    dataset_name: str = "",
) -> SplitData:
    if not 0 < train_ratio < 1:
        raise ValueError("train_ratio must be in (0, 1)")
    rng = np.random.default_rng(seed)
    class_ids = sorted(int(v) for v in np.unique(gt) if int(v) > 0)
    label_map = class_index_map(class_ids)
    train_c, val_c, test_c = [], [], []
    train_l, val_l, test_l = [], [], []
    class_stats = []
    for class_id in class_ids:
        positions = np.column_stack(np.where(gt == class_id))
        order = rng.permutation(len(positions))
        shuffled = positions[order]
        n = len(shuffled)
        n_train = max(1, int(round(n * train_ratio)))
        n_val = max(1, int(round(n * val_ratio))) if n - n_train > 2 else 0
        n_train = min(n_train, n - 1)
        n_val = min(n_val, max(0, n - n_train - 1))
        if test_ratio is None:
            test = shuffled[n_train + n_val:]
        else:
            n_test = max(0, int(round(n * test_ratio)))
            n_test = min(n_test, max(0, n - n_train - n_val))
            test = shuffled[n_train + n_val:n_train + n_val + n_test]
        train, val = shuffled[:n_train], shuffled[n_train:n_train + n_val]
        label = label_map[class_id]
        train_c.append(train.astype(np.int32, copy=False))
        train_l.append(np.full(len(train), label, dtype=np.int64))
        if len(val):
            val_c.append(val.astype(np.int32, copy=False))
            val_l.append(np.full(len(val), label, dtype=np.int64))
        if len(test):
            test_c.append(test.astype(np.int32, copy=False))
            test_l.append(np.full(len(test), label, dtype=np.int64))
        class_stats.append(
            {
                "class_id": class_id,
                "total_count": int(n),
                "train_count": int(len(train)),
                "val_count": int(len(val)),
                "test_count": int(len(test)),
            }
        )
    metadata = {
        "dataset": dataset_name,
        "split_mode": "stratified_ratio",
        "train_ratio": float(train_ratio),
        "val_ratio": float(val_ratio),
        "test_ratio": float(test_ratio) if test_ratio is not None else None,
        "val_source": "ratio",
        "class_stats": class_stats,
    }
    return SplitData(
        np.concatenate(train_c) if train_c else empty_coords(),
        np.concatenate(train_l) if train_l else empty_labels(),
        np.concatenate(val_c) if val_c else empty_coords(),
        np.concatenate(val_l) if val_l else empty_labels(),
        np.concatenate(test_c) if test_c else empty_coords(),
        np.concatenate(test_l) if test_l else empty_labels(),
        metadata,
    )


def build_explicit_counts_split(
    gt: np.ndarray,
    train_counts: dict[int, int],
    val_counts: dict[int, int],
    test_counts: dict[int, int] | None,
    seed: int,
    dataset_name: str = "",
) -> SplitData:
    """Split each class by explicit train/val/test counts (0-based output labels)."""
    rng = np.random.default_rng(seed)
    class_ids = sorted(int(v) for v in np.unique(gt) if int(v) > 0)
    label_map = class_index_map(class_ids)
    train_c, val_c, test_c = [], [], []
    train_l, val_l, test_l = [], [], []
    class_stats = []
    for class_id in class_ids:
        positions = np.column_stack(np.where(gt == class_id))
        total = int(len(positions))
        train_count = int((train_counts or {}).get(class_id, 0))
        val_count = int((val_counts or {}).get(class_id, 0))
        if test_counts is not None:
            test_count = int(test_counts.get(class_id, 0))
        else:
            test_count = total - train_count - val_count
        if train_count < 1:
            raise ValueError(f"class {class_id}: train count must be at least 1")
        if val_count < 0 or test_count < 0:
            raise ValueError(f"class {class_id}: validation/test counts cannot be negative")
        if train_count + val_count + test_count > total:
            raise ValueError(
                f"class {class_id}: {train_count}+{val_count}+{test_count} > {total}"
            )
        shuffled = positions[rng.permutation(total)]
        train = shuffled[:train_count]
        val = shuffled[train_count:train_count + val_count]
        test = shuffled[train_count + val_count:train_count + val_count + test_count]
        label = label_map[class_id]
        train_c.append(train.astype(np.int32, copy=False))
        train_l.append(np.full(len(train), label, dtype=np.int64))
        if len(val):
            val_c.append(val.astype(np.int32, copy=False))
            val_l.append(np.full(len(val), label, dtype=np.int64))
        if len(test):
            test_c.append(test.astype(np.int32, copy=False))
            test_l.append(np.full(len(test), label, dtype=np.int64))
        class_stats.append({
            "class_id": class_id,
            "total_count": total,
            "train_count": train_count,
            "val_count": val_count,
            "test_count": test_count,
        })
    metadata = {
        "dataset": dataset_name,
        "split_mode": "manual_counts" if test_counts is not None else "fixed_count",
        "class_stats": class_stats,
    }
    return SplitData(
        np.concatenate(train_c) if train_c else empty_coords(),
        np.concatenate(train_l) if train_l else empty_labels(),
        np.concatenate(val_c) if val_c else empty_coords(),
        np.concatenate(val_l) if val_l else empty_labels(),
        np.concatenate(test_c) if test_c else empty_coords(),
        np.concatenate(test_l) if test_l else empty_labels(),
        metadata,
    )


def build_predefined_split(
    session: Session,
    version: DatasetVersion,
    sample_size: int,
    use_train_as_val: bool = True,
    store: ObjectStore | None = None,
) -> SplitData:
    train_item = find_split_mask(session, version, sample_size, "train")
    test_item = find_split_mask(session, version, sample_size, "test")
    if train_item is None or test_item is None:
        raise FileNotFoundError(f"Predefined Train{sample_size}/Test{sample_size} masks not found")
    train_mask = load_mask_array(session, train_item, store)
    test_mask = load_mask_array(session, test_item, store)
    class_ids = class_ids_from_counts(version.class_counts)
    if not class_ids:
        class_ids = sorted(
            int(v)
            for v in np.unique(np.concatenate([train_mask, test_mask]))
            if int(v) > 0
        )
    label_map = class_index_map(class_ids)

    def mask_to_coords(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        pos = np.where(mask > 0)
        if len(pos) != 2 or pos[0].size == 0:
            return empty_coords(), empty_labels()
        coords = np.stack(pos, axis=1).astype(np.int32)
        original = mask[pos]
        label_values = []
        for raw in np.unique(original):
            original_id = int(raw)
            if original_id not in label_map:
                raise ValueError(
                    f"Predefined split mask contains class id {original_id} not present in "
                    f"dataset version class ids {class_ids}"
                )
            label_values.append(original_id)
        mapped_lookup = {cid: label_map[cid] for cid in label_values}
        labels = np.vectorize(mapped_lookup.__getitem__, otypes=[np.int64])(original.astype(np.int64))
        return coords, labels

    train_coords, train_labels = mask_to_coords(train_mask)
    test_coords, test_labels = mask_to_coords(test_mask)
    if use_train_as_val:
        val_coords, val_labels = train_coords.copy(), train_labels.copy()
        val_source = "train"
    else:
        val_coords, val_labels = empty_coords(), empty_labels()
        val_source = "none"
    metadata = {
        "dataset": version.dataset_id,
        "split_mode": "predefined",
        "sample_size": int(sample_size),
        "val_source": val_source,
        "train_file": train_item.relative_path,
        "test_file": test_item.relative_path,
        "class_stats": [
            {
                "class_id": cid,
                "train_count": int(np.sum(train_labels == label_map[cid])),
                "val_count": int(np.sum(val_labels == label_map[cid])),
                "test_count": int(np.sum(test_labels == label_map[cid])),
            }
            for cid in class_ids
        ],
    }
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels, metadata)


def load_split_record(
    session: Session, split: Split, store: ObjectStore | None = None
) -> SplitData:
    store = store or get_object_store()
    if split.file_id is None:
        raise ValueError("Split has no stored npz file")
    from ..models import FileRecord

    record = session.get(FileRecord, split.file_id)
    if record is None:
        raise ValueError("Split file record is missing")
    return load_split_npz_bytes(store.read_bytes(record.object_key))


def split_fingerprint(version_id: int, split: SplitData) -> str:
    digest = hashlib.sha256()
    digest.update(f"dataset_version:{version_id}".encode())
    for array in (
        split.train_coords,
        split.train_labels,
        split.val_coords,
        split.val_labels,
        split.test_coords,
        split.test_labels,
    ):
        array = np.ascontiguousarray(array)
        digest.update(str(array.shape).encode())
        digest.update(array.tobytes())
    return digest.hexdigest()


def split_npz_bytes(split: SplitData, extra: dict | None = None) -> bytes:
    buffer = io.BytesIO()
    metadata = dict(split.metadata)
    if extra:
        metadata.update(extra)
    np.savez_compressed(
        buffer,
        train_coords=split.train_coords.astype(np.int32),
        train_labels=split.train_labels.astype(np.int64),
        val_coords=split.val_coords.astype(np.int32),
        val_labels=split.val_labels.astype(np.int64),
        test_coords=split.test_coords.astype(np.int32),
        test_labels=split.test_labels.astype(np.int64),
        metadata=json.dumps(metadata, ensure_ascii=False),
    )
    return buffer.getvalue()


def load_split_npz_bytes(data: bytes) -> SplitData:
    with np.load(io.BytesIO(data), allow_pickle=False) as payload:
        metadata = json.loads(str(payload["metadata"].item())) if "metadata" in payload else {}
        return SplitData(
            payload["train_coords"].astype(np.int32),
            payload["train_labels"].astype(np.int64),
            payload["val_coords"].astype(np.int32),
            payload["val_labels"].astype(np.int64),
            payload["test_coords"].astype(np.int32),
            payload["test_labels"].astype(np.int64),
            metadata,
        )


def create_split_record(
    session: Session,
    version: DatasetVersion,
    config: dict,
    *,
    name: str | None = None,
    store: ObjectStore | None = None,
    gt: np.ndarray | None = None,
) -> Split:
    store = store or get_object_store()
    method = str(config.get("method", "stratified_fixed_count")).lower()
    seed = int(config.get("seed", 42))
    use_train_as_val = bool(config.get("use_train_as_val", True))
    val_ratio = float(config.get("val_ratio", 0.0) or 0.0)

    if gt is None:
        _, gt, _ = load_cube_gt(session, version, store)
    if gt is None:
        raise ValueError("Dataset version has no ground truth; cannot create split")

    def count_map(value) -> dict[int, int]:
        if not isinstance(value, dict):
            return {}
        return {int(key): int(count) for key, count in value.items()}

    train_counts = count_map(config.get("train_counts"))
    val_counts = count_map(config.get("val_counts"))
    test_counts = count_map(config.get("test_counts")) if config.get("test_counts") is not None else None
    fixed_train = config.get("train_count_per_class")
    fixed_val = config.get("val_count_per_class")
    fixed_test = config.get("test_count_per_class")

    if method in {"reference", "reference_protocol", "paper_protocol"}:
        split = build_reference_split(gt, version.dataset.slug if version.dataset else "", seed)
    elif method in {"predefined", "official"}:
        sample_size = int(config.get("sample_size", 25))
        split = build_predefined_split(session, version, sample_size, use_train_as_val, store)
    elif method in {"manual", "manual_counts"} or train_counts:
        split = build_explicit_counts_split(
            gt, train_counts, val_counts, test_counts, seed,
            dataset_name=version.dataset.slug if version.dataset else "",
        )
    elif method in {"ratio", "stratified_ratio"}:
        split = build_stratified_ratio_split(
            gt,
            float(config.get("train_ratio", 0.1)),
            seed,
            val_ratio=val_ratio,
            test_ratio=config.get("test_ratio"),
            dataset_name=version.dataset.slug if version.dataset else "",
        )
    elif fixed_val is not None or fixed_test is not None:
        class_ids = [int(value) for value in np.unique(gt) if int(value) > 0]
        split = build_explicit_counts_split(
            gt,
            {class_id: int(fixed_train or 20) for class_id in class_ids},
            {class_id: int(fixed_val or 0) for class_id in class_ids},
            {class_id: int(fixed_test or 0) for class_id in class_ids} if fixed_test is not None else None,
            seed,
            dataset_name=version.dataset.slug if version.dataset else "",
        )
    else:
        split = build_stratified_fixed_count_split(
            gt,
            int(fixed_train or 20),
            seed,
            val_ratio=val_ratio,
            use_train_as_val=use_train_as_val,
            dataset_name=version.dataset.slug if version.dataset else "",
        )

    fingerprint = split_fingerprint(version.id, split)
    existing = session.scalar(
        select(Split).where(
            Split.dataset_version_id == version.id, Split.fingerprint == fingerprint
        )
    )
    if existing is not None:
        return existing

    counts = split.counts
    split_record = Split(
        dataset_version_id=version.id,
        name=name or f"{method} · seed {seed}",
        method=method,
        seed=seed,
        train_count=counts["train"],
        val_count=counts["val"],
        test_count=counts["test"],
        fingerprint=fingerprint,
    )
    session.add(split_record)
    session.flush()
    split_metadata = dict(split.metadata)
    class_stats = split_metadata.pop("class_stats", [])
    split_metadata.update(config)
    split_metadata["method"] = method
    set_split_metadata(session, split_record, split_metadata, class_stats)

    data = split_npz_bytes(split, {"split_id": split_record.id, "version_id": version.id})
    key = f"splits/{split_record.id}/split.npz"
    record = register_stored(
        session,
        store.put_bytes(key, data, content_type="application/x-npz"),
        filename="split.npz",
        content_type="application/x-npz",
    )
    split_record.file_id = record.id
    session.flush()
    return split_record
