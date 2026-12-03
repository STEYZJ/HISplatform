import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple

import numpy as np
import scipy.io as sio
from torch.utils.data import DataLoader

COMPARISON_ROOT = Path(__file__).resolve().parents[2]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

import common_hsi
from common_hsi.data import normalize_dataset_name as normalize_unified_dataset_name


PAPER_DATASETS: Dict[str, Dict[str, object]] = {
    "Indian_pines": {
        "folder": "Indian_pines",
        "image_file": "Indian_pines_corrected.mat",
        "label_file": "Indian_pines_gt.mat",
        "image_keys": ("indian_pines_corrected", "Indian_pines_corrected", "indian_pines"),
        "label_keys": ("indian_pines_gt", "Indian_pines_gt"),
    },
    "Houston": {
        "folder": "Houston",
        "image_file": "Houston.mat",
        "label_file": "Houston_GT.mat",
        "image_keys": ("Houston",),
        "label_keys": ("Houston_GT", "Houston_gt"),
    },
    "KSC": {
        "folder": "KSC",
        "image_file": "KSC.mat",
        "label_file": "KSC_gt.mat",
        "image_keys": ("KSC", "ksc"),
        "label_keys": ("KSC_gt", "ksc_gt"),
    },
    "Botswana": {
        "folder": "Botswana",
        "image_file": "Botswana.mat",
        "label_file": "Botswana_gt.mat",
        "image_keys": ("Botswana", "Botswana_corrected"),
        "label_keys": ("Botswana_gt",),
    },
}

PAPER_ALIASES = {
    "indianpines": "Indian_pines",
    "indian_pines": "Indian_pines",
    "indian-pines": "Indian_pines",
    "indian": "Indian_pines",
    "houston": "Houston",
    "ksc": "KSC",
    "botswana": "Botswana",
}


@dataclass(frozen=True)
class PreparedData:
    dataset: str
    protocol: str
    cube: np.ndarray
    gt: np.ndarray
    split: common_hsi.SplitData
    in_channels: int
    num_classes: int
    patch_size: int


def default_patch_size(protocol: str) -> int:
    protocol = protocol.strip().lower()
    if protocol == "unified":
        return 13
    if protocol == "paper":
        return 15
    raise ValueError("protocol must be unified or paper")


def normalize_paper_dataset_name(dataset: str) -> str:
    key = dataset.strip()
    normalized = PAPER_ALIASES.get(key.lower().replace(" ", "").replace("_", "_"), key)
    if normalized not in PAPER_DATASETS:
        raise ValueError(f"Unsupported paper dataset: {dataset}. Choices: {sorted(PAPER_DATASETS)}")
    return normalized


def _load_mat_variable(path: str, keys: Sequence[str]) -> np.ndarray:
    data = sio.loadmat(path)
    for key in keys:
        if key in data:
            return np.asarray(data[key])
    available = [key for key in data.keys() if not key.startswith("__")]
    raise KeyError(f"Could not find any of {keys} in {path}. Available keys: {available}")


def load_paper_dataset(dataset: str, data_root: str) -> Tuple[np.ndarray, np.ndarray, str]:
    dataset = normalize_paper_dataset_name(dataset)
    config = PAPER_DATASETS[dataset]
    folder = os.path.join(data_root, str(config["folder"]))
    image_path = os.path.join(folder, str(config["image_file"]))
    label_path = os.path.join(folder, str(config["label_file"]))
    if not os.path.exists(image_path):
        raise FileNotFoundError(image_path)
    if not os.path.exists(label_path):
        raise FileNotFoundError(label_path)
    cube = _load_mat_variable(image_path, config["image_keys"]).astype(np.float32)
    gt = _load_mat_variable(label_path, config["label_keys"]).astype(np.int64)
    if cube.ndim != 3 or gt.ndim != 2:
        raise ValueError(f"Expected cube HxWxC and gt HxW, got {cube.shape} and {gt.shape}")
    if cube.shape[:2] != gt.shape:
        raise ValueError(f"Cube and GT spatial shapes differ: {cube.shape[:2]} vs {gt.shape}")
    return cube, gt, dataset


def _round_half_up(value: float) -> int:
    return int(np.floor(float(value) + 0.5))


def validate_class_labels(gt: np.ndarray) -> int:
    """Return the number of classes and reject non-contiguous / missing GT labels.

    ``num_classes`` is used as the model output width and as the metric matrix
    size.  A GT whose labels are not exactly ``1..num_classes`` (e.g. a missing
    class) would silently shift labels / class rows, so fail loudly instead.
    """
    present = sorted({int(value) for value in np.unique(gt) if int(value) > 0})
    if not present:
        raise ValueError("Ground truth contains no labeled pixels (all zeros).")
    num_classes = int(present[-1])
    expected = list(range(1, num_classes + 1))
    if present != expected:
        missing = sorted(set(expected) - set(present))
        raise ValueError(
            f"Ground-truth labels are not contiguous 1..{num_classes}; "
            f"missing class ids: {missing}. Refusing to guess num_classes."
        )
    return num_classes


def build_paper_split(
    gt: np.ndarray,
    dataset: str,
    seed: int,
    train_count_per_class: int = 20,
    val_ratio: float = 0.05,
) -> common_hsi.SplitData:
    dataset = normalize_paper_dataset_name(dataset)
    rng = np.random.default_rng(seed)
    train_coords_list = []
    train_labels_list = []
    val_coords_list = []
    val_labels_list = []
    test_coords_list = []
    test_labels_list = []
    class_stats = []

    for class_id in sorted(int(value) for value in np.unique(gt) if int(value) > 0):
        positions = np.column_stack(np.where(gt == class_id))
        total_count = int(positions.shape[0])
        if total_count < train_count_per_class:
            raise ValueError(
                f"{dataset} class {class_id} has {total_count} labeled pixels, "
                f"less than paper train_count_per_class={train_count_per_class}"
            )
        shuffled = positions[rng.permutation(total_count)]
        train_count = int(train_count_per_class)
        requested_val_count = _round_half_up(total_count * val_ratio)
        val_count = min(requested_val_count, max(0, total_count - train_count))
        train_coords = shuffled[:train_count]
        val_coords = shuffled[train_count : train_count + val_count]
        test_coords = shuffled[train_count + val_count :]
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
                "class_id": class_id,
                "total_count": total_count,
                "train_count": int(train_coords.shape[0]),
                "val_count": int(val_coords.shape[0]),
                "test_count": int(test_coords.shape[0]),
            }
        )

    train_coords = np.concatenate(train_coords_list, axis=0)
    train_labels = np.concatenate(train_labels_list, axis=0)
    val_coords = np.concatenate(val_coords_list, axis=0) if val_coords_list else np.empty((0, 2), dtype=np.int32)
    val_labels = np.concatenate(val_labels_list, axis=0) if val_labels_list else np.empty((0,), dtype=np.int64)
    test_coords = np.concatenate(test_coords_list, axis=0) if test_coords_list else np.empty((0, 2), dtype=np.int32)
    test_labels = np.concatenate(test_labels_list, axis=0) if test_labels_list else np.empty((0,), dtype=np.int64)
    return common_hsi.SplitData(
        train_coords=train_coords,
        train_labels=train_labels,
        val_coords=val_coords,
        val_labels=val_labels,
        test_coords=test_coords,
        test_labels=test_labels,
        metadata={
            "dataset": dataset,
            "split_mode": "paper",
            "split_source": "CP-Transformer paper protocol",
            "paper_source": "CP-Transformer TGRS 2025",
            "train_count_per_class": int(train_count_per_class),
            "val_ratio": float(val_ratio),
            "val_ratio_on_total": float(val_ratio),
            "test_scope": "remaining_labeled_pixels",
            "seed": int(seed),
            "class_stats": class_stats,
        },
    )


def prepare_data(
    dataset: str,
    protocol: str,
    split_mode: str,
    data_root: str,
    seed: int,
    patch_size: int,
    train_count_per_class=None,
    sample_size=None,
    val_ratio: float = 0.0,
    use_train_as_val: bool = True,
    max_train_samples: int = 0,
    max_val_samples: int = 0,
    max_test_samples: int = 0,
    paper_train_count: int = 20,
    paper_val_ratio: float = 0.05,
) -> PreparedData:
    protocol = protocol.strip().lower()
    if protocol == "unified":
        dataset_name = normalize_unified_dataset_name(dataset)
        cube, gt = common_hsi.load_dataset(dataset_name, data_root)
        cube = common_hsi.normalize_cube(cube)
        split = common_hsi.build_unified_split(
            gt,
            dataset_name,
            data_root=data_root,
            split_mode=split_mode,
            train_count_per_class=train_count_per_class,
            sample_size=sample_size,
            seed=seed,
            val_ratio=val_ratio,
            use_train_as_val=use_train_as_val,
        )
    elif protocol == "paper":
        cube, gt, dataset_name = load_paper_dataset(dataset, data_root)
        cube = common_hsi.normalize_cube(cube)
        split = build_paper_split(
            gt,
            dataset_name,
            seed=seed,
            train_count_per_class=paper_train_count,
            val_ratio=paper_val_ratio,
        )
    else:
        raise ValueError("protocol must be unified or paper")

    split = common_hsi.limit_split(
        split,
        max_train=max_train_samples,
        max_val=max_val_samples,
        max_test=max_test_samples,
        seed=seed,
    )
    return PreparedData(
        dataset=dataset_name,
        protocol=protocol,
        cube=cube,
        gt=gt,
        split=split,
        in_channels=int(cube.shape[-1]),
        num_classes=validate_class_labels(gt),
        patch_size=int(patch_size),
    )


def split_fingerprint(split: common_hsi.SplitData) -> Dict[str, object]:
    """Deterministic fingerprint of the split coordinates/labels.

    Recorded in every run summary so a finished run can be traced back to an
    exact train/val/test partition even though the split seed is random.
    """
    fingerprint: Dict[str, object] = {}
    for name in ("train", "val", "test"):
        coords = np.asarray(getattr(split, f"{name}_coords"))
        labels = np.asarray(getattr(split, f"{name}_labels"))
        digest = hashlib.sha256()
        digest.update(str(tuple(coords.shape)).encode("utf-8"))
        digest.update(np.ascontiguousarray(coords, dtype=np.int64).tobytes())
        digest.update(str(tuple(labels.shape)).encode("utf-8"))
        digest.update(np.ascontiguousarray(labels, dtype=np.int64).tobytes())
        fingerprint[f"{name}_sha256"] = digest.hexdigest()
        fingerprint[f"{name}_count"] = int(labels.shape[0])
    return fingerprint


def save_split_npz(split: common_hsi.SplitData, path: str) -> None:
    """Persist the exact split arrays for later replay / audit."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    np.savez_compressed(
        path,
        train_coords=split.train_coords.astype(np.int32),
        train_labels=split.train_labels.astype(np.int64),
        val_coords=split.val_coords.astype(np.int32),
        val_labels=split.val_labels.astype(np.int64),
        test_coords=split.test_coords.astype(np.int32),
        test_labels=split.test_labels.astype(np.int64),
    )


def create_loaders(
    prepared: PreparedData,
    batch_size: int,
    eval_batch_size: int,
    num_workers: int = 0,
    augment: bool = False,
    pin_memory: bool = False,
    allow_train_as_val: bool = False,
):
    """Build train/val/test loaders.

    The validation loader is ``None`` when the split defines no validation
    pixels (e.g. the PaviaU reference protocol).  It is deliberately *not*
    silently replaced by the training set: selecting "best" checkpoints on
    training accuracy is a leak.  ``allow_train_as_val`` only exists for
    debugging legacy pipelines.
    """
    extractor = common_hsi.PatchExtractor(prepared.cube, prepared.patch_size)
    train_dataset = common_hsi.PatchDataset(
        extractor,
        prepared.split.train_coords,
        prepared.split.train_labels,
        augment=augment,
    )
    if prepared.split.val_labels.size:
        val_coords = prepared.split.val_coords
        val_labels = prepared.split.val_labels
    elif allow_train_as_val:
        val_coords = prepared.split.train_coords
        val_labels = prepared.split.train_labels
    else:
        val_coords = None
        val_labels = None
    test_dataset = common_hsi.PatchDataset(
        extractor,
        prepared.split.test_coords,
        prepared.split.test_labels,
        augment=False,
    )
    val_dataset = (
        common_hsi.PatchDataset(extractor, val_coords, val_labels, augment=False)
        if val_coords is not None
        else None
    )
    loader_kwargs = {"num_workers": int(num_workers), "pin_memory": bool(pin_memory)}
    val_loader = (
        DataLoader(val_dataset, batch_size=eval_batch_size, shuffle=False, drop_last=False, **loader_kwargs)
        if val_dataset is not None
        else None
    )
    return (
        DataLoader(train_dataset, batch_size=batch_size, shuffle=True, drop_last=False, **loader_kwargs),
        val_loader,
        DataLoader(test_dataset, batch_size=eval_batch_size, shuffle=False, drop_last=False, **loader_kwargs),
    )
