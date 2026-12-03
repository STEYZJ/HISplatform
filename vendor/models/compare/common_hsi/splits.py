import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import scipy.io as sio

from .data import DEFAULT_DATA_ROOT, REQUESTED_DATASETS, dataset_dir, normalize_dataset_name


DATASET_COMPARE_PROFILES: Dict[str, Dict[str, object]] = {
    "Botswana": {
        "core": (20, 50, 100),
        "max_train_count_per_class": 200,
        "split_note": "matches Mamba_test mainline: stratified_fixed_count when no Train/Test files exist",
    },
    "PaviaU": {
        "core": (20, 50, 100),
        "max_train_count_per_class": 200,
        "split_note": "matches Mamba_test mainline: stratified_fixed_count when no Train/Test files exist",
    },
    "KSC": {
        "core": (10, 20, 50),
        "max_train_count_per_class": 70,
        "split_note": "matches Mamba_test mainline: stratified_fixed_count when no Train/Test files exist",
    },
    "WHU-Hi-LongKou": {
        "core": (25, 50, 100),
        "max_train_count_per_class": 100,
        "split_note": "matches Mamba_test mainline: predefined Train/Test files are preferred",
    },
}
DEFAULT_TRAIN_COUNT_PER_CLASS = {
    dataset_name: int(profile["core"][0]) for dataset_name, profile in DATASET_COMPARE_PROFILES.items()
}

REFERENCE_PROTOCOLS: Dict[str, Dict[str, object]] = {
    "Botswana": {
        "reference": "paper Table 2",
        "counts_source": "paper_tables_2_to_5",
        "train_counts": {
            1: 20,
            2: 20,
            3: 20,
            4: 20,
            5: 20,
            6: 20,
            7: 20,
            8: 20,
            9: 20,
            10: 20,
            11: 20,
            12: 20,
            13: 20,
            14: 20,
        },
        "val_counts": {
            1: 14,
            2: 5,
            3: 13,
            4: 11,
            5: 13,
            6: 13,
            7: 13,
            8: 10,
            9: 16,
            10: 12,
            11: 15,
            12: 9,
            13: 13,
            14: 5,
        },
        "test_counts": {
            1: 236,
            2: 76,
            3: 218,
            4: 184,
            5: 236,
            6: 236,
            7: 226,
            8: 173,
            9: 278,
            10: 216,
            11: 270,
            12: 152,
            13: 235,
            14: 70,
        },
    },
    "KSC": {
        "reference": "paper Table 3",
        "counts_source": "paper_tables_2_to_5",
        "train_counts": {
            1: 20,
            2: 20,
            3: 20,
            4: 20,
            5: 20,
            6: 20,
            7: 20,
            8: 20,
            9: 20,
            10: 20,
            11: 20,
            12: 20,
            13: 20,
        },
        "val_counts": {
            1: 38,
            2: 12,
            3: 13,
            4: 13,
            5: 8,
            6: 11,
            7: 5,
            8: 22,
            9: 26,
            10: 20,
            11: 21,
            12: 25,
            13: 46,
        },
        "test_counts": {
            1: 703,
            2: 211,
            3: 223,
            4: 219,
            5: 133,
            6: 198,
            7: 80,
            8: 389,
            9: 474,
            10: 364,
            11: 378,
            12: 458,
            13: 861,
        },
    },
    "PaviaU": {
        "reference": "paper Table 4",
        "counts_source": "paper_tables_2_to_5",
        "train_counts": {
            1: 20,
            2: 20,
            3: 20,
            4: 20,
            5: 20,
            6: 20,
            7: 20,
            8: 20,
            9: 20,
        },
        "val_counts": {
            1: 0,
            2: 0,
            3: 0,
            4: 0,
            5: 0,
            6: 0,
            7: 0,
            8: 0,
            9: 0,
        },
        "test_counts": {
            1: 6611,
            2: 18629,
            3: 2079,
            4: 3044,
            5: 1325,
            6: 5009,
            7: 1310,
            8: 3662,
            9: 927,
        },
    },
    "WHU-Hi-LongKou": {
        "reference": "paper Table 5 / WD-SSMamba",
        "counts_source": "paper_tables_2_to_5",
        "train_counts": {
            1: 20,
            2: 20,
            3: 20,
            4: 20,
            5: 20,
            6: 20,
            7: 20,
            8: 20,
            9: 20,
        },
        "val_counts": {
            1: 172,
            2: 41,
            3: 15,
            4: 315,
            5: 20,
            6: 59,
            7: 335,
            8: 35,
            9: 36,
        },
        "test_counts": {
            1: 34239,
            2: 8233,
            3: 2916,
            4: 62797,
            5: 4031,
            6: 11695,
            7: 66621,
            8: 6989,
            9: 5103,
        },
    },
}


@dataclass(frozen=True)
class SplitData:
    train_coords: np.ndarray
    train_labels: np.ndarray
    val_coords: np.ndarray
    val_labels: np.ndarray
    test_coords: np.ndarray
    test_labels: np.ndarray
    metadata: Dict[str, object] = field(default_factory=dict)


def _empty_coords() -> np.ndarray:
    return np.empty((0, 2), dtype=np.int32)


def _empty_labels() -> np.ndarray:
    return np.empty((0,), dtype=np.int64)


def _load_mat_first_variable(path: str, preferred_key: str) -> np.ndarray:
    data = sio.loadmat(path)
    if preferred_key in data:
        return np.asarray(data[preferred_key])
    for key, value in data.items():
        if not key.startswith("__"):
            return np.asarray(value)
    raise KeyError(f"No array variable found in {path}")


def predefined_split_paths(
    dataset_name: str,
    sample_size: int,
    data_root: str = DEFAULT_DATA_ROOT,
) -> Tuple[str, str]:
    dataset_name = normalize_dataset_name(dataset_name)
    split_dir = os.path.join(dataset_dir(dataset_name, data_root), "Training samples and test samples")
    return os.path.join(split_dir, f"Train{sample_size}.mat"), os.path.join(split_dir, f"Test{sample_size}.mat")


def has_predefined_split(dataset_name: str, sample_size: int, data_root: str = DEFAULT_DATA_ROOT) -> bool:
    train_path, test_path = predefined_split_paths(dataset_name, int(sample_size), data_root)
    return os.path.exists(train_path) and os.path.exists(test_path)


def positions_and_labels_from_mask(mask: np.ndarray, zero_based: bool = True) -> Tuple[np.ndarray, np.ndarray]:
    pos = np.where(mask > 0)
    if len(pos) != 2 or pos[0].size == 0:
        return _empty_coords(), _empty_labels()
    coords = np.stack(pos, axis=1).astype(np.int32)
    labels = mask[pos].astype(np.int64)
    if zero_based:
        labels = labels - 1
    return coords, labels


def split_to_masks(split: SplitData, shape: Tuple[int, int], one_based_labels: bool = True) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    train_mask = np.zeros(shape, dtype=np.int32)
    val_mask = np.zeros(shape, dtype=np.int32)
    test_mask = np.zeros(shape, dtype=np.int32)

    def fill(mask: np.ndarray, coords: np.ndarray, labels: np.ndarray) -> None:
        if coords.size == 0:
            return
        values = labels.astype(np.int64) + (1 if one_based_labels else 0)
        mask[coords[:, 0], coords[:, 1]] = values.astype(np.int32)

    fill(train_mask, split.train_coords, split.train_labels)
    fill(val_mask, split.val_coords, split.val_labels)
    fill(test_mask, split.test_coords, split.test_labels)
    return train_mask, val_mask, test_mask


def _class_stats_from_coords(
    class_ids: List[int],
    train_labels: np.ndarray,
    test_labels: np.ndarray,
    val_labels: Optional[np.ndarray] = None,
) -> List[Dict[str, int]]:
    stats = []
    val_labels = _empty_labels() if val_labels is None else val_labels
    for class_id in class_ids:
        label = class_id - 1
        stats.append(
            {
                "class_id": int(class_id),
                "train_count": int(np.sum(train_labels == label)),
                "val_count": int(np.sum(val_labels == label)),
                "test_count": int(np.sum(test_labels == label)),
            }
        )
    return stats


def load_predefined_split(
    dataset_name: str,
    sample_size: int,
    data_root: str = DEFAULT_DATA_ROOT,
    use_train_as_val: bool = True,
) -> SplitData:
    dataset_name = normalize_dataset_name(dataset_name)
    train_path, test_path = predefined_split_paths(dataset_name, int(sample_size), data_root)
    if not os.path.exists(train_path) or not os.path.exists(test_path):
        raise FileNotFoundError(f"Missing predefined split files: {train_path}, {test_path}")

    train_mask = _load_mat_first_variable(train_path, f"Train{sample_size}").astype(np.int32)
    test_mask = _load_mat_first_variable(test_path, f"Test{sample_size}").astype(np.int32)
    train_coords, train_labels = positions_and_labels_from_mask(train_mask, zero_based=True)
    test_coords, test_labels = positions_and_labels_from_mask(test_mask, zero_based=True)
    if use_train_as_val:
        val_coords = train_coords.copy()
        val_labels = train_labels.copy()
        val_source = "train"
    else:
        val_coords = _empty_coords()
        val_labels = _empty_labels()
        val_source = "none"
    class_ids = sorted(int(class_id) for class_id in np.unique(np.concatenate([train_mask, test_mask])) if int(class_id) > 0)
    metadata = {
        "dataset": dataset_name,
        "split_mode": "predefined",
        "split_source": "official_predefined",
        "sample_size": int(sample_size),
        "train_count_per_class": None,
        "val_source": val_source,
        "train_file": train_path,
        "test_file": test_path,
        "class_stats": _class_stats_from_coords(class_ids, train_labels, test_labels, val_labels),
    }
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels, metadata)


def allocate_validation_counts_from_class_pools(class_pool_counts: List[int], val_ratio: float) -> List[int]:
    if val_ratio <= 0.0:
        return [0 for _ in class_pool_counts]
    pool_counts = [max(0, int(count)) for count in class_pool_counts]
    total_pool = int(sum(pool_counts))
    if total_pool <= 1:
        return [0 for _ in pool_counts]
    target_val_total = int(round(total_pool * val_ratio))
    target_val_total = max(1, target_val_total)
    target_val_total = min(target_val_total, total_pool - 1)
    raw_counts = [count * val_ratio for count in pool_counts]
    val_counts = [min(count, int(np.floor(raw))) for count, raw in zip(pool_counts, raw_counts)]
    remaining = int(target_val_total - sum(val_counts))
    if remaining > 0:
        allocation_order = sorted(
            range(len(pool_counts)),
            key=lambda idx: (raw_counts[idx] - val_counts[idx], pool_counts[idx]),
            reverse=True,
        )
        for class_index in allocation_order:
            if remaining <= 0:
                break
            if val_counts[class_index] < pool_counts[class_index]:
                val_counts[class_index] += 1
                remaining -= 1
    return [int(count) for count in val_counts]


def _round_half_up(value: float) -> int:
    return int(np.floor(float(value) + 0.5))


def _resolve_reference_counts(
    count_spec: object,
    class_id: int,
    total_count: int,
    default: int = 0,
) -> int:
    if isinstance(count_spec, dict):
        return int(count_spec.get(class_id, default))
    if count_spec is None:
        return int(default)
    return int(count_spec)


def build_reference_protocol_split(
    gt: np.ndarray,
    dataset_name: str,
    seed: int,
) -> SplitData:
    dataset_name = normalize_dataset_name(dataset_name)
    if dataset_name not in REFERENCE_PROTOCOLS:
        raise ValueError(f"No reference protocol is defined for dataset: {dataset_name}")
    protocol = REFERENCE_PROTOCOLS[dataset_name]
    rng = np.random.default_rng(seed)
    class_ids = sorted(int(class_id) for class_id in np.unique(gt) if int(class_id) > 0)

    train_coords_list: List[np.ndarray] = []
    val_coords_list: List[np.ndarray] = []
    test_coords_list: List[np.ndarray] = []
    train_labels_list: List[np.ndarray] = []
    val_labels_list: List[np.ndarray] = []
    test_labels_list: List[np.ndarray] = []
    class_stats: List[Dict[str, int]] = []

    train_count_spec = protocol.get("train_counts")
    val_count_spec = protocol.get("val_counts")
    test_count_spec = protocol.get("test_counts")
    val_ratio_on_total = protocol.get("val_ratio_on_total")

    for class_id in class_ids:
        positions = np.column_stack(np.where(gt == class_id))
        total_count = int(positions.shape[0])
        train_count = _resolve_reference_counts(train_count_spec, class_id, total_count)
        if val_ratio_on_total is not None:
            val_count = _round_half_up(total_count * float(val_ratio_on_total))
        else:
            val_count = _resolve_reference_counts(val_count_spec, class_id, total_count)
        if train_count <= 0:
            raise ValueError(f"Reference protocol for {dataset_name} gives non-positive train count for class {class_id}")
        if train_count + val_count > total_count:
            raise ValueError(
                f"Reference protocol for {dataset_name} class {class_id} needs "
                f"{train_count} train + {val_count} val, but only has {total_count} labeled pixels"
            )
        if test_count_spec is None:
            test_count = total_count - train_count - val_count
        else:
            test_count = _resolve_reference_counts(
                test_count_spec,
                class_id,
                total_count,
                total_count - train_count - val_count,
            )
        if train_count + val_count + test_count > total_count:
            raise ValueError(
                f"Reference protocol for {dataset_name} class {class_id} needs "
                f"{train_count} train + {val_count} val + {test_count} test, "
                f"but only has {total_count} labeled pixels"
            )

        shuffled = positions[rng.permutation(total_count)]
        train_coords = shuffled[:train_count]
        val_coords = shuffled[train_count : train_count + val_count]
        test_start = train_count + val_count
        test_coords = shuffled[test_start : test_start + test_count]
        unused_count = total_count - train_count - val_count - test_count
        label = class_id - 1

        train_coords_list.append(train_coords.astype(np.int32, copy=False))
        train_labels_list.append(np.full(train_coords.shape[0], label, dtype=np.int64))
        if val_coords.size > 0:
            val_coords_list.append(val_coords.astype(np.int32, copy=False))
            val_labels_list.append(np.full(val_coords.shape[0], label, dtype=np.int64))
        if test_coords.size > 0:
            test_coords_list.append(test_coords.astype(np.int32, copy=False))
            test_labels_list.append(np.full(test_coords.shape[0], label, dtype=np.int64))
        class_stats.append(
            {
                "class_id": int(class_id),
                "total_count": total_count,
                "train_count": int(train_coords.shape[0]),
                "val_count": int(val_coords.shape[0]),
                "test_count": int(test_coords.shape[0]),
                "unused_count": int(unused_count),
            }
        )

    train_coords = np.concatenate(train_coords_list, axis=0) if train_coords_list else _empty_coords()
    train_labels = np.concatenate(train_labels_list, axis=0) if train_labels_list else _empty_labels()
    val_coords = np.concatenate(val_coords_list, axis=0) if val_coords_list else _empty_coords()
    val_labels = np.concatenate(val_labels_list, axis=0) if val_labels_list else _empty_labels()
    test_coords = np.concatenate(test_coords_list, axis=0) if test_coords_list else _empty_coords()
    test_labels = np.concatenate(test_labels_list, axis=0) if test_labels_list else _empty_labels()

    metadata = {
        "dataset": dataset_name,
        "split_mode": "reference_protocol",
        "split_source": "reference_protocol",
        "reference": protocol.get("reference"),
        "reference_counts_source": protocol.get("counts_source", "reference_protocol"),
        "sample_size": None,
        "train_count_per_class": None,
        "val_ratio": float(val_ratio_on_total or 0.0),
        "val_source": "reference" if val_labels.size > 0 else "none",
        "unused_count": int(sum(item["unused_count"] for item in class_stats)),
        "class_stats": class_stats,
    }
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels, metadata)


def build_stratified_fixed_count_split(
    gt: np.ndarray,
    dataset_name: str,
    train_count_per_class: int,
    seed: int,
    val_ratio: float = 0.0,
    use_train_as_val: bool = True,
) -> SplitData:
    dataset_name = normalize_dataset_name(dataset_name)
    if train_count_per_class <= 0:
        raise ValueError("train_count_per_class must be positive")
    rng = np.random.default_rng(seed)
    class_ids = sorted(int(class_id) for class_id in np.unique(gt) if int(class_id) > 0)
    remaining_counts: List[int] = []
    positions_by_class: Dict[int, np.ndarray] = {}

    for class_id in class_ids:
        positions = np.column_stack(np.where(gt == class_id))
        class_count = int(positions.shape[0])
        if class_count < train_count_per_class:
            raise ValueError(
                f"class {class_id} has {class_count} labeled pixels, "
                f"less than train_count_per_class={train_count_per_class}"
            )
        positions_by_class[class_id] = positions
        remaining_counts.append(max(0, class_count - train_count_per_class))

    val_counts = allocate_validation_counts_from_class_pools(remaining_counts, val_ratio)
    train_coords_list: List[np.ndarray] = []
    val_coords_list: List[np.ndarray] = []
    test_coords_list: List[np.ndarray] = []
    train_labels_list: List[np.ndarray] = []
    val_labels_list: List[np.ndarray] = []
    test_labels_list: List[np.ndarray] = []
    class_stats: List[Dict[str, int]] = []

    for class_index, class_id in enumerate(class_ids):
        positions = positions_by_class[class_id]
        shuffled = positions[rng.permutation(positions.shape[0])]
        train_coords = shuffled[:train_count_per_class]
        remaining = shuffled[train_count_per_class:]
        val_count = int(val_counts[class_index])
        if remaining.shape[0] <= 1:
            val_count = 0
        else:
            val_count = min(val_count, remaining.shape[0] - 1)
        val_coords = remaining[:val_count]
        test_coords = remaining[val_count:]
        label = class_id - 1

        train_coords_list.append(train_coords.astype(np.int32, copy=False))
        train_labels_list.append(np.full(train_coords.shape[0], label, dtype=np.int64))
        if val_coords.size > 0:
            val_coords_list.append(val_coords.astype(np.int32, copy=False))
            val_labels_list.append(np.full(val_coords.shape[0], label, dtype=np.int64))
        if test_coords.size > 0:
            test_coords_list.append(test_coords.astype(np.int32, copy=False))
            test_labels_list.append(np.full(test_coords.shape[0], label, dtype=np.int64))
        class_stats.append(
            {
                "class_id": int(class_id),
                "total_count": int(positions.shape[0]),
                "train_count": int(train_coords.shape[0]),
                "val_count": int(val_coords.shape[0]),
                "test_count": int(test_coords.shape[0]),
            }
        )

    train_coords = np.concatenate(train_coords_list, axis=0) if train_coords_list else _empty_coords()
    train_labels = np.concatenate(train_labels_list, axis=0) if train_labels_list else _empty_labels()
    explicit_val_coords = np.concatenate(val_coords_list, axis=0) if val_coords_list else _empty_coords()
    explicit_val_labels = np.concatenate(val_labels_list, axis=0) if val_labels_list else _empty_labels()
    test_coords = np.concatenate(test_coords_list, axis=0) if test_coords_list else _empty_coords()
    test_labels = np.concatenate(test_labels_list, axis=0) if test_labels_list else _empty_labels()

    if explicit_val_labels.size > 0:
        val_coords = explicit_val_coords
        val_labels = explicit_val_labels
        val_source = "val_ratio"
    elif use_train_as_val:
        val_coords = train_coords.copy()
        val_labels = train_labels.copy()
        val_source = "train"
    else:
        val_coords = _empty_coords()
        val_labels = _empty_labels()
        val_source = "none"

    metadata = {
        "dataset": dataset_name,
        "split_mode": "stratified_fixed_count",
        "split_source": "stratified_fixed_count",
        "sample_size": None,
        "train_count_per_class": int(train_count_per_class),
        "val_ratio": float(val_ratio),
        "val_source": val_source,
        "class_stats": class_stats,
    }
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels, metadata)


def build_unified_split(
    gt: np.ndarray,
    dataset_name: str,
    data_root: str = DEFAULT_DATA_ROOT,
    split_mode: str = "auto",
    train_count_per_class: Optional[int] = None,
    sample_size: Optional[int] = None,
    seed: int = 3407,
    val_ratio: float = 0.0,
    use_train_as_val: bool = True,
) -> SplitData:
    dataset_name = normalize_dataset_name(dataset_name)
    if dataset_name not in REQUESTED_DATASETS:
        raise ValueError(f"Unsupported requested dataset: {dataset_name}")
    if train_count_per_class is None:
        train_count_per_class = DEFAULT_TRAIN_COUNT_PER_CLASS[dataset_name]
    if sample_size is None:
        sample_size = int(train_count_per_class)
    normalized_split_mode = split_mode.strip().lower()
    if normalized_split_mode == "fixed_count":
        normalized_split_mode = "stratified_fixed_count"
    if normalized_split_mode in {"paper", "paper_protocol", "reference_based"}:
        normalized_split_mode = "reference_protocol"
    if normalized_split_mode not in {"auto", "predefined", "stratified_fixed_count", "reference_protocol"}:
        raise ValueError(
            "split_mode must be one of auto, predefined, stratified_fixed_count, "
            "reference_protocol, paper_protocol, reference_based"
        )

    if normalized_split_mode == "auto":
        if has_predefined_split(dataset_name, sample_size, data_root):
            normalized_split_mode = "predefined"
        else:
            normalized_split_mode = "stratified_fixed_count"

    if normalized_split_mode == "reference_protocol":
        split = build_reference_protocol_split(gt, dataset_name, seed)
    elif normalized_split_mode == "predefined":
        split = load_predefined_split(dataset_name, sample_size, data_root, use_train_as_val)
    else:
        split = build_stratified_fixed_count_split(
            gt,
            dataset_name,
            int(train_count_per_class),
            seed,
            val_ratio=val_ratio,
            use_train_as_val=use_train_as_val,
        )
    metadata = dict(split.metadata)
    metadata["requested_split_mode"] = split_mode
    metadata["seed"] = int(seed)
    return SplitData(
        split.train_coords,
        split.train_labels,
        split.val_coords,
        split.val_labels,
        split.test_coords,
        split.test_labels,
        metadata,
    )


def limit_split(
    split: SplitData,
    max_train: Optional[int] = 0,
    max_val: Optional[int] = 0,
    max_test: Optional[int] = 0,
    seed: int = 0,
) -> SplitData:
    rng = np.random.default_rng(seed)

    def take(coords: np.ndarray, labels: np.ndarray, limit: Optional[int]):
        if limit is None or limit <= 0 or labels.shape[0] <= limit:
            return coords, labels
        indices = rng.choice(labels.shape[0], size=limit, replace=False)
        return coords[indices], labels[indices]

    train_coords, train_labels = take(split.train_coords, split.train_labels, max_train)
    val_coords, val_labels = take(split.val_coords, split.val_labels, max_val)
    test_coords, test_labels = take(split.test_coords, split.test_labels, max_test)
    metadata = dict(split.metadata)
    metadata["limited"] = {
        "max_train": int(max_train or 0),
        "max_val": int(max_val or 0),
        "max_test": int(max_test or 0),
    }
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels, metadata)


def save_split_npz(split: SplitData, path: str, gt_shape: Optional[Tuple[int, int]] = None, patch_size: int = 13) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    metadata = dict(split.metadata)
    metadata["patch_size"] = int(patch_size)
    if gt_shape is not None:
        metadata["gt_shape"] = [int(gt_shape[0]), int(gt_shape[1])]
    np.savez_compressed(
        path,
        train_coords=split.train_coords.astype(np.int32),
        train_labels=split.train_labels.astype(np.int64),
        val_coords=split.val_coords.astype(np.int32),
        val_labels=split.val_labels.astype(np.int64),
        test_coords=split.test_coords.astype(np.int32),
        test_labels=split.test_labels.astype(np.int64),
        metadata=json.dumps(metadata, ensure_ascii=False),
    )
