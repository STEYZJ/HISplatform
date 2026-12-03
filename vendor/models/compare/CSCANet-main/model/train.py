import argparse
import copy
import os
import sys
import time
from operator import truediv
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np
import scipy.io as sio
from sklearn.decomposition import PCA
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    cohen_kappa_score,
    confusion_matrix,
)
import torch
import torch.nn as nn
import torch.optim as optim

from model import CSCANet, get_cls_map, record

MODEL_DATA_ROOT = MODEL_ROOT / "data"
PROJECT_DATA_ROOT = PROJECT_ROOT / "data"
COMPARISON_ROOT = PROJECT_ROOT.parent
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import DEFAULT_PATCH_SIZE, build_unified_split, split_to_masks

DEFAULT_DATA_ROOT = Path(os.environ.get("HSI_DATA_ROOT", "/data2/lzj/lab/Mamba_test/dataset"))
DEFAULT_DATASET = "PaviaU"
DEFAULT_SPLIT_MODE = "auto"
DEFAULT_SAMPLE_SIZE = 100
DEFAULT_TRAIN_COUNT_PER_CLASS = None
DEFAULT_VAL_COUNT_PER_CLASS = 0
DEFAULT_HANCHUAN_TRAIN100_SUBSET_PER_CLASS = 20
DEFAULT_HANCHUAN_TEST_VAL_RATIO = 0.005
DEFAULT_BATCH_SIZE = 64
DEFAULT_PCA_COMPONENTS = 30
DEFAULT_EPOCHS = 150
DEFAULT_ITERATIONS = 10
DEFAULT_SEED = 345

DATASET_ALIASES = {
    "botswana": "Botswana",
    "ksc": "KSC",
    "hanchuan": "WHU-Hi-HanChuan",
    "whu-hi-hanchuan": "WHU-Hi-HanChuan",
    "honghu": "WHU-Hi-HongHu",
    "whu-hi-honghu": "WHU-Hi-HongHu",
    "longkou": "WHU-Hi-LongKou",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "houston": "Houston",
}

DATASET_CONFIGS: Dict[str, Dict[str, object]] = {
    "Botswana": {
        "data_dir": "Botswana",
        "data_files": ("Botswana.mat",),
        "gt_files": ("Botswana_gt.mat",),
        "data_key": "Botswana",
        "gt_key": "Botswana_gt",
        "report_tag": "BW",
        "class_names": tuple(f"class_{idx}" for idx in range(1, 15)),
    },
    "KSC": {
        "data_dir": "KSC",
        "data_files": ("KSC.mat",),
        "gt_files": ("KSC_gt.mat",),
        "data_key": "KSC",
        "gt_key": "KSC_gt",
        "report_tag": "KSC",
        "class_names": tuple(f"class_{idx}" for idx in range(1, 14)),
    },
    "WHU-Hi-HanChuan": {
        "data_dir": "WHU-Hi-HanChuan",
        "data_files": ("WHU_Hi_HanChuan.mat",),
        "gt_files": ("WHU_Hi_HanChuan_gt.mat",),
        "data_key": "WHU_Hi_HanChuan",
        "gt_key": "WHU_Hi_HanChuan_gt",
        "report_tag": "HC",
        "class_names": (
            "Strawberry",
            "Cowpea",
            "Soybean",
            "Sorghum",
            "Water-spinach",
            "Watermelon",
            "Greens",
            "Trees",
            "Grass",
            "Red-roof",
            "Gray-roof",
            "Plastic",
            "Bare-soil",
            "Roads",
            "Bright-object",
            "Water",
        ),
    },
    "WHU-Hi-HongHu": {
        "data_dir": "WHU-Hi-HongHu",
        "data_files": ("WHU_Hi_HongHu.mat",),
        "gt_files": ("WHU_Hi_HongHu_gt.mat",),
        "data_key": "WHU_Hi_HongHu",
        "gt_key": "WHU_Hi_HongHu_gt",
        "report_tag": "HH",
        "class_names": (
            "Red roof",
            "Road",
            "Bare soil",
            "Cotton",
            "Cotton firewood",
            "Rape",
            "Chinese cabbage",
            "Pakchoi",
            "Cabbage",
            "Tuber mustard",
            "Brassica parachinensis",
            "Brassica chinensis",
            "Small Brassica chinensis",
            "Lactuca sativa",
            "Lettuce",
            "Film covered lettuce",
            "Romaine lettuce",
            "Carrot",
            "White radish",
            "Garlic sprout",
            "Broad bean",
            "Tree",
        ),
    },
    "WHU-Hi-LongKou": {
        "data_dir": "WHU-Hi-LongKou",
        "data_files": ("WHU_Hi_LongKou.mat",),
        "gt_files": ("WHU_Hi_LongKou_gt.mat",),
        "data_key": "WHU_Hi_LongKou",
        "gt_key": "WHU_Hi_LongKou_gt",
        "report_tag": "LK",
        "class_names": (
            "Corn",
            "Cotton",
            "Sesame",
            "Broad-leaf soybean",
            "Narrow-leaf soybean",
            "Rice",
            "Water",
            "Roads and houses",
            "Mixed weed",
        ),
    },
    "PaviaU": {
        "data_dir": "PaviaU",
        "data_files": ("PaviaU.mat",),
        "gt_files": ("PaviaU_gt.mat",),
        "data_key": None,
        "gt_key": None,
        "report_tag": "PU",
        "class_names": (
            "Asphalt",
            "Meadows",
            "Gravel",
            "Trees",
            "Painted metal sheets",
            "Bare Soil",
            "Bitumen",
            "Self-Blocking Bricks",
            "Shadows",
        ),
    },
    "Houston": {
        "data_dir": "Houston",
        "data_files": ("Houston.mat",),
        "gt_files": ("Houston_GT.mat", "Houston_gt.mat"),
        "data_key": None,
        "gt_key": None,
        "report_tag": "HT",
        "class_names": (
            "Healthy grass",
            "Stressed grass",
            "Synthetic grass",
            "Trees",
            "Soil",
            "Water",
            "Residential",
            "Commercial",
            "Road",
            "Highway",
            "Railway",
            "Parking Lot 1",
            "Parking Lot 2",
            "Tennis Court",
            "Running Track",
        ),
    },
}

PAPER_PROTOCOL_SPLITS: Dict[str, Dict[str, Sequence[int]]] = {
    "PaviaU": {
        "train_counts": (22, 21, 16, 21, 11, 21, 15, 20, 9),
        "val_counts": (63, 181, 18, 29, 11, 46, 10, 34, 8),
        "test_counts": (6241, 17965, 1797, 2883, 1102, 4526, 971, 3330, 787),
    },
    "WHU-Hi-LongKou": {
        "train_counts": (20, 20, 20, 20, 20, 20, 20, 20, 20),
        "val_counts": (172, 41, 15, 315, 20, 59, 335, 35, 36),
        "test_counts": (34239, 8233, 2916, 62797, 4031, 11695, 66621, 6989, 5103),
    },
    "WHU-Hi-HongHu": {
        "train_counts": (20,) * 22,
        "val_counts": (70, 17, 109, 816, 31, 222, 120, 20, 54, 61, 54, 44, 112, 36, 4, 36, 14, 16, 43, 17, 6, 20),
        "test_counts": (13871, 3395, 21612, 162369, 6087, 44235, 23883, 3934, 10665, 12233, 10861, 8810, 22295, 7220, 898, 7126, 2896, 3101, 8569, 3369, 1222, 3920),
    },
    "Houston": {
        "train_counts": (20, 19, 19, 19, 19, 18, 20, 19, 19, 19, 18, 19, 18, 18, 19),
        "val_counts": (53, 53, 25, 53, 53, 7, 53, 52, 53, 52, 53, 52, 14, 12, 24),
        "test_counts": (1000, 1011, 480, 1003, 1003, 136, 1019, 1001, 1006, 984, 1001, 989, 271, 235, 449),
    },
}


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CSCANet training with fixed-count and paper-protocol dataset splits."
    )
    parser.add_argument("--dataset", type=str, default=DEFAULT_DATASET, help="Dataset name or alias.")
    parser.add_argument(
        "--split-mode",
        type=str,
        default=DEFAULT_SPLIT_MODE,
        choices=("auto", "paper_protocol", "predefined", "fixed_count", "stratified_fixed_count", "reference_protocol"),
        help="auto follows Mamba_test: predefined Train/Test files first, otherwise stratified_fixed_count.",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=DEFAULT_SAMPLE_SIZE,
        help="Only used by split-mode=predefined, corresponding to TrainXX.mat / TestXX.mat.",
    )
    parser.add_argument(
        "--train-count-per-class",
        type=int,
        default=DEFAULT_TRAIN_COUNT_PER_CLASS,
        help="Used by stratified_fixed_count; default follows the Mamba_test core profile for each dataset.",
    )
    parser.add_argument(
        "--val-count-per-class",
        type=int,
        default=DEFAULT_VAL_COUNT_PER_CLASS,
        help="Only used by split-mode=fixed_count.",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--patch-size", type=int, default=DEFAULT_PATCH_SIZE)
    parser.add_argument("--pca-components", type=int, default=DEFAULT_PCA_COMPONENTS)
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS)
    parser.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--output-root", type=str, default=str(PROJECT_ROOT / "result"))
    return parser.parse_args(argv)


def normalize_dataset_name(name: str) -> str:
    normalized = DATASET_ALIASES.get(name.strip().lower(), name.strip())
    if normalized not in DATASET_CONFIGS:
        raise ValueError(
            f"Unsupported dataset `{name}`. Available: {sorted(DATASET_CONFIGS.keys())}"
        )
    return normalized


def seed_everything(seed: int) -> None:
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def resolve_dataset_dir(dataset_name: str) -> Path:
    data_dir = str(DATASET_CONFIGS[dataset_name]["data_dir"])
    candidate_dirs = (
        DEFAULT_DATA_ROOT / data_dir,
        MODEL_DATA_ROOT / data_dir,
        PROJECT_DATA_ROOT / data_dir,
    )
    for candidate in candidate_dirs:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"Dataset directory for {dataset_name} not found. Checked: {candidate_dirs}"
    )


def find_existing_file(base_dir: Path, candidates: Sequence[str]) -> Path:
    for candidate in candidates:
        file_path = base_dir / candidate
        if file_path.exists():
            return file_path
    raise FileNotFoundError(
        f"None of the expected files exist under {base_dir}: {tuple(candidates)}"
    )


def load_mat_array(
    file_path: Path,
    preferred_key: Optional[str] = None,
    key_contains: Optional[str] = None,
) -> np.ndarray:
    mat = sio.loadmat(file_path)
    if preferred_key is not None and preferred_key in mat:
        return mat[preferred_key]

    valid_keys = [key for key in mat.keys() if not key.startswith("__")]
    if key_contains is not None:
        matched = [key for key in valid_keys if key_contains.lower() in key.lower()]
        if matched:
            return mat[matched[0]]

    if not valid_keys:
        raise KeyError(f"No usable MATLAB variables found in {file_path}")
    return mat[valid_keys[0]]


def load_data(dataset_name: str) -> Tuple[np.ndarray, np.ndarray]:
    config = DATASET_CONFIGS[dataset_name]
    dataset_dir = resolve_dataset_dir(dataset_name)
    data_path = find_existing_file(dataset_dir, config["data_files"])
    label_path = find_existing_file(dataset_dir, config["gt_files"])
    data = load_mat_array(data_path, preferred_key=config.get("data_key")).astype(np.float32)
    labels = load_mat_array(
        label_path,
        preferred_key=config.get("gt_key"),
        key_contains="gt",
    ).astype(np.int32)
    return data, labels


def applyPCA(X: np.ndarray, numComponents: int) -> np.ndarray:
    newX = np.reshape(X, (-1, X.shape[2]))
    pca = PCA(n_components=numComponents, whiten=True)
    newX = pca.fit_transform(newX)
    return np.reshape(newX, (X.shape[0], X.shape[1], numComponents))


def padWithZeros(X: np.ndarray, margin: int = 2) -> np.ndarray:
    newX = np.zeros(
        (X.shape[0] + 2 * margin, X.shape[1] + 2 * margin, X.shape[2]),
        dtype=X.dtype,
    )
    x_offset = margin
    y_offset = margin
    newX[
        x_offset:X.shape[0] + x_offset,
        y_offset:X.shape[1] + y_offset,
        :
    ] = X
    return newX


def createImageCubes(
    X: np.ndarray,
    y: np.ndarray,
    windowSize: int = 5,
    removeZeroLabels: bool = True,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    margin = int((windowSize - 1) / 2)
    zeroPaddedX = padWithZeros(X, margin=margin)
    total_pixels = X.shape[0] * X.shape[1]
    patchesData = np.zeros(
        (total_pixels, windowSize, windowSize, X.shape[2]),
        dtype=X.dtype,
    )
    patchesLabels = np.zeros((total_pixels,), dtype=np.int64)
    patchPositions = np.zeros((total_pixels, 2), dtype=np.int32)

    patchIndex = 0
    for row in range(margin, zeroPaddedX.shape[0] - margin):
        for col in range(margin, zeroPaddedX.shape[1] - margin):
            patch = zeroPaddedX[
                row - margin:row + margin + 1,
                col - margin:col + margin + 1,
            ]
            patchesData[patchIndex] = patch
            original_row = row - margin
            original_col = col - margin
            patchesLabels[patchIndex] = y[original_row, original_col]
            patchPositions[patchIndex] = (original_row, original_col)
            patchIndex += 1

    if removeZeroLabels:
        valid_mask = patchesLabels > 0
        patchesData = patchesData[valid_mask]
        patchesLabels = patchesLabels[valid_mask] - 1
        patchPositions = patchPositions[valid_mask]

    return patchesData, patchesLabels, patchPositions


def load_split_mask_file(file_path: Path, expected_key: str) -> np.ndarray:
    mat = sio.loadmat(file_path)
    if expected_key in mat:
        return mat[expected_key].astype(np.int32)
    first_key = next(key for key in mat.keys() if not key.startswith("__"))
    return mat[first_key].astype(np.int32)


def build_predefined_split_masks(
    dataset_name: str,
    ground_truth: np.ndarray,
    sample_size: int,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    dataset_dir = resolve_dataset_dir(dataset_name)
    split_dir = dataset_dir / "Training samples and test samples"
    train_file = split_dir / f"Train{sample_size}.mat"
    test_file = split_dir / f"Test{sample_size}.mat"
    if not train_file.exists() or not test_file.exists():
        raise FileNotFoundError(
            f"Expected predefined split files at {train_file} and {test_file}."
        )

    train_mask = load_split_mask_file(train_file, f"Train{sample_size}")
    test_mask = load_split_mask_file(test_file, f"Test{sample_size}")
    if train_mask.shape != ground_truth.shape or test_mask.shape != ground_truth.shape:
        raise ValueError(
            f"Split mask shape mismatch for {dataset_name}: "
            f"gt={ground_truth.shape}, train={train_mask.shape}, test={test_mask.shape}"
        )

    if dataset_name == "WHU-Hi-HanChuan" and sample_size == 100:
        return build_hanchuan_train100_split_masks(
            ground_truth=ground_truth,
            train100_mask=train_mask,
            test100_mask=test_mask,
            seed=seed,
        )

    val_mask = np.zeros_like(ground_truth, dtype=np.int32)
    class_ids = sorted(int(class_id) for class_id in np.unique(ground_truth) if int(class_id) > 0)
    class_stats: List[Dict[str, int]] = []
    for class_id in class_ids:
        class_stats.append(
            {
                "class_id": class_id,
                "train_count": int(np.count_nonzero(train_mask == class_id)),
                "val_count": 0,
                "test_count": int(np.count_nonzero(test_mask == class_id)),
            }
        )
    return train_mask, val_mask, test_mask, class_stats


def build_hanchuan_train100_split_masks(
    ground_truth: np.ndarray,
    train100_mask: np.ndarray,
    test100_mask: np.ndarray,
    seed: int,
    train_count_per_class: int = DEFAULT_HANCHUAN_TRAIN100_SUBSET_PER_CLASS,
    val_ratio: float = DEFAULT_HANCHUAN_TEST_VAL_RATIO,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    rng = np.random.default_rng(seed)
    train_mask = np.zeros_like(ground_truth, dtype=np.int32)
    val_mask = np.zeros_like(ground_truth, dtype=np.int32)
    test_mask = np.zeros_like(ground_truth, dtype=np.int32)
    class_stats: List[Dict[str, int]] = []

    class_ids = sorted(int(class_id) for class_id in np.unique(ground_truth) if int(class_id) > 0)
    for class_id in class_ids:
        train_positions_all = np.argwhere(train100_mask == class_id).astype(np.int32)
        test_positions_all = np.argwhere(test100_mask == class_id).astype(np.int32)

        available_train = int(train_positions_all.shape[0])
        available_test = int(test_positions_all.shape[0])
        if available_train < train_count_per_class:
            raise ValueError(
                f"HanChuan class {class_id} only has {available_train} samples in Train100, "
                f"but {train_count_per_class} are required."
            )
        if available_test <= 1:
            raise ValueError(
                f"HanChuan class {class_id} only has {available_test} samples in Test100, "
                "which is not enough to split into validation and test."
            )

        train_perm = rng.permutation(available_train)
        selected_train = train_positions_all[train_perm[:train_count_per_class]]

        test_perm = rng.permutation(available_test)
        shuffled_test = test_positions_all[test_perm]
        val_count = int(round(available_test * val_ratio))
        val_count = max(1, val_count)
        val_count = min(val_count, available_test - 1)
        selected_val = shuffled_test[:val_count]
        selected_test = shuffled_test[val_count:]

        train_mask[selected_train[:, 0], selected_train[:, 1]] = class_id
        val_mask[selected_val[:, 0], selected_val[:, 1]] = class_id
        test_mask[selected_test[:, 0], selected_test[:, 1]] = class_id

        class_stats.append(
            {
                "class_id": class_id,
                "train100_count": available_train,
                "test100_count": available_test,
                "train_count": int(selected_train.shape[0]),
                "val_count": int(selected_val.shape[0]),
                "test_count": int(selected_test.shape[0]),
                "val_ratio": float(val_ratio),
            }
        )

    return train_mask, val_mask, test_mask, class_stats


def build_fixed_count_split_masks(
    ground_truth: np.ndarray,
    train_count_per_class: int,
    val_count_per_class: int,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    rng = np.random.default_rng(seed)
    train_mask = np.zeros_like(ground_truth, dtype=np.int32)
    val_mask = np.zeros_like(ground_truth, dtype=np.int32)
    test_mask = np.zeros_like(ground_truth, dtype=np.int32)
    class_stats: List[Dict[str, int]] = []

    class_ids = sorted(int(class_id) for class_id in np.unique(ground_truth) if int(class_id) > 0)
    for class_id in class_ids:
        positions = np.argwhere(ground_truth == class_id).astype(np.int32)
        total_count = int(positions.shape[0])
        required = train_count_per_class + val_count_per_class
        if total_count <= required:
            raise ValueError(
                f"Class {class_id} only has {total_count} samples, "
                f"which is not enough for train={train_count_per_class}, val={val_count_per_class}."
            )

        shuffled_positions = positions[rng.permutation(total_count)]
        train_positions = shuffled_positions[:train_count_per_class]
        val_positions = shuffled_positions[
            train_count_per_class:train_count_per_class + val_count_per_class
        ]
        test_positions = shuffled_positions[train_count_per_class + val_count_per_class:]

        if train_positions.size > 0:
            train_mask[train_positions[:, 0], train_positions[:, 1]] = class_id
        if val_positions.size > 0:
            val_mask[val_positions[:, 0], val_positions[:, 1]] = class_id
        if test_positions.size > 0:
            test_mask[test_positions[:, 0], test_positions[:, 1]] = class_id

        class_stats.append(
            {
                "class_id": class_id,
                "train_count": int(train_positions.shape[0]),
                "val_count": int(val_positions.shape[0]),
                "test_count": int(test_positions.shape[0]),
            }
        )

    return train_mask, val_mask, test_mask, class_stats


def _positions_and_labels_from_mask(mask: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    positions = np.argwhere(mask > 0).astype(np.int32)
    labels = mask[mask > 0].astype(np.int64)
    return positions, labels


def build_exact_whu_paper_protocol_masks(
    dataset_name: str,
    ground_truth: np.ndarray,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    protocol = PAPER_PROTOCOL_SPLITS[dataset_name]
    dataset_dir = resolve_dataset_dir(dataset_name)
    split_dir = dataset_dir / "Training samples and test samples"
    train_file = split_dir / "Train100.mat"
    test_file = split_dir / "Test100.mat"
    if not train_file.exists() or not test_file.exists():
        raise FileNotFoundError(
            f"{dataset_name} paper protocol expects Train100/Test100 at {split_dir}."
        )

    train_mask_full = load_split_mask_file(train_file, "Train100")
    test_mask_full = load_split_mask_file(test_file, "Test100")
    if train_mask_full.shape != ground_truth.shape or test_mask_full.shape != ground_truth.shape:
        raise ValueError(
            f"{dataset_name} Train100/Test100 shape mismatch with ground truth."
        )

    rng = np.random.default_rng(seed)
    train_positions_all, train_labels_all = _positions_and_labels_from_mask(train_mask_full)
    test_positions_all, test_labels_all = _positions_and_labels_from_mask(test_mask_full)

    train_mask = np.zeros_like(ground_truth, dtype=np.int32)
    val_mask = np.zeros_like(ground_truth, dtype=np.int32)
    test_mask = np.zeros_like(ground_truth, dtype=np.int32)
    class_stats: List[Dict[str, int]] = []

    class_ids = sorted(int(class_id) for class_id in np.unique(train_labels_all) if int(class_id) > 0)
    train_counts = tuple(int(v) for v in protocol["train_counts"])
    val_counts = tuple(int(v) for v in protocol["val_counts"])
    test_counts = tuple(int(v) for v in protocol["test_counts"])
    if not (len(class_ids) == len(train_counts) == len(val_counts) == len(test_counts)):
        raise ValueError(
            f"{dataset_name} paper protocol class counts do not match the dataset labels."
        )

    total_requested_test = 0
    total_actual_test = 0

    for class_index, class_id in enumerate(class_ids):
        class_train_positions = train_positions_all[train_labels_all == class_id]
        class_test_positions = test_positions_all[test_labels_all == class_id]
        train_count = train_counts[class_index]
        val_count = val_counts[class_index]
        test_count = test_counts[class_index]

        if class_train_positions.shape[0] < train_count:
            raise ValueError(
                f"{dataset_name} class {class_id} only has {class_train_positions.shape[0]} "
                f"samples in Train100, but paper protocol needs {train_count}."
            )
        if class_test_positions.shape[0] < val_count:
            raise ValueError(
                f"{dataset_name} class {class_id} only has {class_test_positions.shape[0]} "
                f"samples in Test100, but paper protocol needs {val_count} validation samples."
            )

        train_perm = rng.permutation(class_train_positions.shape[0])
        selected_train_positions = class_train_positions[train_perm[:train_count]]

        test_perm = rng.permutation(class_test_positions.shape[0])
        shuffled_test_positions = class_test_positions[test_perm]
        selected_val_positions = shuffled_test_positions[:val_count]
        available_test_count = shuffled_test_positions.shape[0] - val_count
        effective_test_count = test_count
        if available_test_count < test_count:
            shortage = test_count - available_test_count
            if dataset_name == "WHU-Hi-LongKou" and class_id == 9 and shortage == 10:
                effective_test_count = available_test_count
            else:
                raise ValueError(
                    f"{dataset_name} class {class_id} only has {available_test_count} remaining "
                    f"test samples after validation, but paper protocol needs {test_count}."
                )
        selected_test_positions = shuffled_test_positions[
            val_count:val_count + effective_test_count
        ]

        train_mask[
            selected_train_positions[:, 0],
            selected_train_positions[:, 1],
        ] = class_id
        val_mask[
            selected_val_positions[:, 0],
            selected_val_positions[:, 1],
        ] = class_id
        test_mask[
            selected_test_positions[:, 0],
            selected_test_positions[:, 1],
        ] = class_id

        class_stats.append(
            {
                "class_id": class_id,
                "train100_count": int(class_train_positions.shape[0]),
                "test100_count": int(class_test_positions.shape[0]),
                "train_count": int(selected_train_positions.shape[0]),
                "val_count": int(selected_val_positions.shape[0]),
                "test_count": int(selected_test_positions.shape[0]),
                "requested_test_count": int(test_count),
            }
        )
        total_requested_test += int(test_count)
        total_actual_test += int(selected_test_positions.shape[0])

    if dataset_name == "WHU-Hi-LongKou" and total_actual_test != total_requested_test:
        print(
            "Warning: WHU-Hi-LongKou official Test100 is short by 10 class-9 pixels "
            f"compared with the paper table. Using the actual available {total_actual_test} test samples."
        )

    return train_mask, val_mask, test_mask, class_stats


def build_generic_paper_protocol_masks(
    dataset_name: str,
    ground_truth: np.ndarray,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    protocol = PAPER_PROTOCOL_SPLITS[dataset_name]
    rng = np.random.default_rng(seed)
    train_mask = np.zeros_like(ground_truth, dtype=np.int32)
    val_mask = np.zeros_like(ground_truth, dtype=np.int32)
    test_mask = np.zeros_like(ground_truth, dtype=np.int32)
    class_stats: List[Dict[str, int]] = []

    train_counts = tuple(int(v) for v in protocol["train_counts"])
    val_counts = tuple(int(v) for v in protocol["val_counts"])
    test_counts = tuple(int(v) for v in protocol["test_counts"])
    class_ids = sorted(int(class_id) for class_id in np.unique(ground_truth) if int(class_id) > 0)
    if not (len(train_counts) == len(val_counts) == len(test_counts) == len(class_ids)):
        raise ValueError(
            f"{dataset_name} paper protocol class counts do not match the dataset labels."
        )

    for class_index, class_id in enumerate(class_ids):
        positions = np.argwhere(ground_truth == class_id).astype(np.int32)
        class_count = int(positions.shape[0])
        train_count = train_counts[class_index]
        val_count = val_counts[class_index]
        test_count = test_counts[class_index]
        required = train_count + val_count + test_count
        if class_count < required:
            raise ValueError(
                f"{dataset_name} class {class_id} only has {class_count} samples, "
                f"but paper protocol needs {required} "
                f"(train={train_count}, val={val_count}, test={test_count})."
            )

        shuffled_positions = positions[rng.permutation(class_count)]
        train_positions = shuffled_positions[:train_count]
        val_positions = shuffled_positions[train_count:train_count + val_count]
        test_positions = shuffled_positions[
            train_count + val_count:train_count + val_count + test_count
        ]

        train_mask[train_positions[:, 0], train_positions[:, 1]] = class_id
        val_mask[val_positions[:, 0], val_positions[:, 1]] = class_id
        test_mask[test_positions[:, 0], test_positions[:, 1]] = class_id

        class_stats.append(
            {
                "class_id": class_id,
                "total_count": class_count,
                "train_count": train_count,
                "val_count": val_count,
                "test_count": test_count,
                "unused_count": int(class_count - required),
            }
        )

    return train_mask, val_mask, test_mask, class_stats


def build_paper_protocol_masks(
    dataset_name: str,
    ground_truth: np.ndarray,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    if dataset_name not in PAPER_PROTOCOL_SPLITS:
        raise ValueError(
            f"paper_protocol is not configured for {dataset_name}. "
            f"Available: {sorted(PAPER_PROTOCOL_SPLITS.keys())}"
        )

    if dataset_name in {"WHU-Hi-HongHu", "WHU-Hi-LongKou"}:
        return build_exact_whu_paper_protocol_masks(dataset_name, ground_truth, seed)
    return build_generic_paper_protocol_masks(dataset_name, ground_truth, seed)


def build_split_masks(
    dataset_name: str,
    ground_truth: np.ndarray,
    args: argparse.Namespace,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Dict[str, int]]]:
    if args.split_mode == "paper_protocol":
        return build_paper_protocol_masks(dataset_name, ground_truth, args.seed)
    if args.split_mode in {"auto", "predefined", "fixed_count", "stratified_fixed_count", "reference_protocol"}:
        common_split_mode = "stratified_fixed_count" if args.split_mode == "fixed_count" else args.split_mode
        sample_size = args.sample_size if args.sample_size != DEFAULT_SAMPLE_SIZE or args.split_mode == "predefined" else None
        train_count = args.train_count_per_class if args.train_count_per_class is not None else sample_size
        split = build_unified_split(
            ground_truth,
            dataset_name,
            data_root=str(DEFAULT_DATA_ROOT),
            split_mode=common_split_mode,
            train_count_per_class=train_count,
            sample_size=sample_size,
            seed=args.seed,
            val_ratio=float(args.val_ratio),
            use_train_as_val=True,
        )
        train_mask, val_mask, test_mask = split_to_masks(split, ground_truth.shape, one_based_labels=True)
        args.resolved_split_metadata = split.metadata
        return train_mask, val_mask, test_mask, list(split.metadata.get("class_stats", []))
    raise ValueError(f"Unsupported split mode: {args.split_mode}")


def build_position_index_map(
    image_shape: Tuple[int, int],
    patch_positions: np.ndarray,
) -> np.ndarray:
    position_to_index = np.full(image_shape, -1, dtype=np.int64)
    indices = np.arange(patch_positions.shape[0], dtype=np.int64)
    position_to_index[patch_positions[:, 0], patch_positions[:, 1]] = indices
    return position_to_index


def mask_to_indices(mask: np.ndarray, position_to_index: np.ndarray) -> np.ndarray:
    positions = np.argwhere(mask > 0).astype(np.int32)
    if positions.size == 0:
        return np.empty((0,), dtype=np.int64)
    indices = position_to_index[positions[:, 0], positions[:, 1]]
    if np.any(indices < 0):
        raise ValueError("Found split positions that do not map to labeled patch indices.")
    return indices


def patches_to_model_input(patches: np.ndarray) -> np.ndarray:
    return patches.transpose(0, 3, 1, 2)[:, np.newaxis, :, :, :].astype(np.float32)


class PatchDataset(torch.utils.data.Dataset):
    def __init__(self, features: np.ndarray, labels: np.ndarray):
        self.x_data = torch.FloatTensor(features)
        self.y_data = torch.LongTensor(labels)

    def __getitem__(self, index: int) -> Tuple[torch.Tensor, torch.Tensor]:
        return self.x_data[index], self.y_data[index]

    def __len__(self) -> int:
        return int(self.x_data.shape[0])


def create_data_loaders(
    args: argparse.Namespace,
) -> Tuple[
    torch.utils.data.DataLoader,
    Optional[torch.utils.data.DataLoader],
    torch.utils.data.DataLoader,
    torch.utils.data.DataLoader,
    np.ndarray,
    Dict[str, object],
]:
    dataset_name = normalize_dataset_name(args.dataset)
    dataset_config = DATASET_CONFIGS[dataset_name]

    X, y = load_data(dataset_name)
    print(f"Dataset: {dataset_name}")
    print("Hyperspectral data shape:", X.shape)
    print("Label shape:", y.shape)

    print("\n... ... PCA transformation ... ...")
    X_pca = applyPCA(X, numComponents=args.pca_components)
    print("Data shape after PCA:", X_pca.shape)

    print("\n... ... create data cubes ... ...")
    all_patches, all_labels, all_positions = createImageCubes(
        X_pca,
        y,
        windowSize=args.patch_size,
    )
    print("Data cube X shape:", all_patches.shape)
    print("Data cube y shape:", all_labels.shape)

    train_mask, val_mask, test_mask, class_stats = build_split_masks(dataset_name, y, args)
    position_to_index = build_position_index_map(y.shape, all_positions)

    train_indices = mask_to_indices(train_mask, position_to_index)
    val_indices = mask_to_indices(val_mask, position_to_index)
    test_indices = mask_to_indices(test_mask, position_to_index)

    print("\n... ... split summary ... ...")
    print("Train samples:", int(train_indices.shape[0]))
    print("Val samples:", int(val_indices.shape[0]))
    print("Test samples:", int(test_indices.shape[0]))

    all_features = patches_to_model_input(all_patches)
    train_features = all_features[train_indices]
    test_features = all_features[test_indices]
    train_labels = all_labels[train_indices]
    test_labels = all_labels[test_indices]

    val_loader: Optional[torch.utils.data.DataLoader] = None
    if val_indices.size > 0:
        val_features = all_features[val_indices]
        val_labels = all_labels[val_indices]
        val_loader = torch.utils.data.DataLoader(
            dataset=PatchDataset(val_features, val_labels),
            batch_size=args.batch_size,
            shuffle=False,
            num_workers=0,
            drop_last=False,
        )

    train_loader = torch.utils.data.DataLoader(
        dataset=PatchDataset(train_features, train_labels),
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=0,
        drop_last=False,
    )
    test_loader = torch.utils.data.DataLoader(
        dataset=PatchDataset(test_features, test_labels),
        batch_size=args.batch_size,
        shuffle=False,
        num_workers=0,
        drop_last=False,
    )
    all_data_loader = torch.utils.data.DataLoader(
        dataset=PatchDataset(all_features, all_labels),
        batch_size=args.batch_size,
        shuffle=False,
        num_workers=0,
        drop_last=False,
    )

    runtime = {
        "dataset_name": dataset_name,
        "dataset_config": dataset_config,
        "num_classes": len(dataset_config["class_names"]),
        "class_stats": class_stats,
        "split_metadata": getattr(args, "resolved_split_metadata", {}),
        "train_count": int(train_indices.shape[0]),
        "val_count": int(val_indices.shape[0]),
        "test_count": int(test_indices.shape[0]),
    }
    return train_loader, val_loader, test_loader, all_data_loader, y, runtime


def train(
    train_loader: torch.utils.data.DataLoader,
    epochs: int,
    num_classes: int,
    val_loader: Optional[torch.utils.data.DataLoader] = None,
    seed: Optional[int] = None,
) -> Tuple[nn.Module, torch.device, int, Optional[float]]:
    if seed is not None:
        seed_everything(seed)

    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    net = CSCANet.CSCANet(num_classes=num_classes).to(device)
    criterion = nn.CrossEntropyLoss()
    optimizer = optim.Adam(net.parameters(), lr=0.0005)

    best_state = copy.deepcopy(net.state_dict())
    best_epoch = 0
    best_val_acc: Optional[float] = None

    for epoch in range(epochs):
        net.train()
        epoch_loss = 0.0
        step_count = 0
        for data, target in train_loader:
            data = data.to(device)
            target = target.to(device)
            outputs = net(data)
            loss = criterion(outputs, target)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            epoch_loss += float(loss.item())
            step_count += 1

        avg_loss = epoch_loss / max(step_count, 1)
        if val_loader is not None and len(val_loader.dataset) > 0:
            val_acc, val_loss = record.evaluate_accuracy(val_loader, net, criterion, device)
            val_acc = float(val_acc) * 100.0
            val_loss_value = float(val_loss.detach().cpu().item())
            if best_val_acc is None or val_acc >= best_val_acc:
                best_val_acc = val_acc
                best_epoch = epoch + 1
                best_state = copy.deepcopy(net.state_dict())
            print(
                f"[Epoch: {epoch + 1}] [train loss avg: {avg_loss:.4f}] "
                f"[val OA: {val_acc:.2f}] [val loss: {val_loss_value:.4f}]"
            )
        else:
            best_epoch = epoch + 1
            best_state = copy.deepcopy(net.state_dict())
            print(f"[Epoch: {epoch + 1}] [train loss avg: {avg_loss:.4f}]")

    net.load_state_dict(best_state)
    print("Finished Training")
    return net, device, best_epoch, best_val_acc


def test(
    device: torch.device,
    net: nn.Module,
    data_loader: torch.utils.data.DataLoader,
) -> Tuple[np.ndarray, np.ndarray]:
    net.eval()
    y_pred_list: List[np.ndarray] = []
    y_true_list: List[np.ndarray] = []
    with torch.no_grad():
        for inputs, labels in data_loader:
            inputs = inputs.to(device)
            outputs = net(inputs)
            predictions = np.argmax(outputs.detach().cpu().numpy(), axis=1)
            y_pred_list.append(predictions)
            y_true_list.append(labels.numpy())

    if not y_pred_list:
        return np.empty((0,), dtype=np.int64), np.empty((0,), dtype=np.int64)
    return np.concatenate(y_pred_list), np.concatenate(y_true_list)


def AA_andEachClassAccuracy(confusion: np.ndarray) -> Tuple[np.ndarray, float]:
    list_diag = np.diag(confusion)
    list_raw_sum = np.sum(confusion, axis=1)
    each_acc = np.nan_to_num(truediv(list_diag, list_raw_sum))
    average_acc = np.mean(each_acc)
    return each_acc, average_acc


def acc_reports(
    y_test: np.ndarray,
    y_pred_test: np.ndarray,
    target_names: Sequence[str],
) -> Tuple[str, float, np.ndarray, np.ndarray, float, float]:
    classification = classification_report(
        y_test,
        y_pred_test,
        digits=4,
        target_names=list(target_names),
        zero_division=0,
    )
    oa = accuracy_score(y_test, y_pred_test)
    confusion = confusion_matrix(y_test, y_pred_test)
    each_acc, aa = AA_andEachClassAccuracy(confusion)
    kappa = cohen_kappa_score(y_test, y_pred_test)
    return classification, oa * 100, confusion, each_acc * 100, aa * 100, kappa * 100


def build_run_tag(args: argparse.Namespace, dataset_name: str) -> str:
    report_tag = str(DATASET_CONFIGS[dataset_name]["report_tag"])
    split_count = args.train_count_per_class if args.train_count_per_class is not None else "default"
    if args.split_mode == "auto":
        return f"{report_tag}_auto_patch{args.patch_size}_train{split_count}"
    if args.split_mode == "paper_protocol":
        return f"{report_tag}_paper_protocol"
    if args.split_mode == "predefined":
        return f"{report_tag}_sample{args.sample_size}"
    if args.split_mode == "stratified_fixed_count":
        return f"{report_tag}_stratified_train{split_count}"
    return (
        f"{report_tag}_fixed_train{split_count}"
        f"_val{args.val_count_per_class}"
    )


def write_split_report_header(
    report_path: Path,
    args: argparse.Namespace,
    runtime: Dict[str, object],
) -> None:
    with report_path.open("w", encoding="utf-8") as file:
        file.write(f"Dataset: {runtime['dataset_name']}\n")
        file.write(f"Split Mode: {args.split_mode}\n")
        if args.split_mode == "predefined":
            file.write(f"Sample Size: {args.sample_size}\n")
        if args.split_mode in {"fixed_count", "stratified_fixed_count", "auto"}:
            file.write(f"Train Count Per Class: {args.train_count_per_class}\n")
            file.write(f"Val Count Per Class: {args.val_count_per_class}\n")
            file.write(f"Val Ratio: {args.val_ratio}\n")
        file.write(f"Resolved Split: {runtime.get('split_metadata', {})}\n")
        file.write(f"PCA Components: {args.pca_components}\n")
        file.write(f"Patch Size: {args.patch_size}\n")
        file.write(f"Batch Size: {args.batch_size}\n")
        file.write(f"Epochs: {args.epochs}\n")
        file.write(f"Iterations: {args.iterations}\n")
        file.write(f"Seed: {args.seed}\n")
        file.write(f"Train Samples: {runtime['train_count']}\n")
        file.write(f"Val Samples: {runtime['val_count']}\n")
        file.write(f"Test Samples: {runtime['test_count']}\n\n")
        file.write("Per-class split stats:\n")
        for stats in runtime["class_stats"]:
            file.write(f"{stats}\n")
        file.write("\n")


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = parse_args(argv)
    dataset_name = normalize_dataset_name(args.dataset)
    args.dataset = dataset_name
    run_tag = build_run_tag(args, dataset_name)

    output_root = Path(args.output_root)
    checkpoint_dir = output_root / "cla_pth" / run_tag
    report_dir = output_root / "report"
    map_dir = output_root / "classification_maps"
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"CSCANet_{run_tag}.txt"

    train_loader, val_loader, test_loader, all_data_loader, ground_truth, runtime = create_data_loaders(args)
    write_split_report_header(report_path, args, runtime)

    KAPPA: List[float] = []
    OA: List[float] = []
    AA: List[float] = []
    TRAINING_TIME: List[float] = []
    TESTING_TIME: List[float] = []
    CLASSES_NUM = int(runtime["num_classes"])
    ELEMENT_ACC = np.zeros((args.iterations, CLASSES_NUM))

    for index_iter in range(args.iterations):
        print("iter:", index_iter)
        train_seed = args.seed + index_iter
        tic1 = time.perf_counter()
        net, device, best_epoch, best_val_acc = train(
            train_loader,
            epochs=args.epochs,
            num_classes=CLASSES_NUM,
            val_loader=val_loader,
            seed=train_seed,
        )
        toc1 = time.perf_counter()

        print("CSCANet parameters:", sum(param.numel() for param in net.parameters()))
        torch.save(
            net.state_dict(),
            checkpoint_dir / f"{run_tag}_{index_iter}.pth",
        )

        tic2 = time.perf_counter()
        y_pred_test, y_test = test(device, net, test_loader)
        toc2 = time.perf_counter()

        classification, oa, confusion, each_acc, aa, kappa = acc_reports(
            y_test,
            y_pred_test,
            runtime["dataset_config"]["class_names"],
        )
        with report_path.open("a", encoding="utf-8") as file:
            file.write(f"Iteration {index_iter} Classification Report:\n")
            file.write(classification)
            file.write("\n")
            file.write(f"Best Epoch: {best_epoch}\n")
            if best_val_acc is not None:
                file.write(f"Best Val OA: {best_val_acc:.2f}\n")
            file.write("\n")

        KAPPA.append(kappa)
        OA.append(oa)
        AA.append(aa)
        TRAINING_TIME.append(toc1 - tic1)
        TESTING_TIME.append(toc2 - tic2)
        ELEMENT_ACC[index_iter, :] = each_acc
        get_cls_map.get_cls_map(
            net,
            device,
            all_data_loader,
            ground_truth,
            index_iter,
            output_prefix=run_tag,
            output_dir=map_dir,
        )

    record.record_output(
        OA,
        AA,
        KAPPA,
        ELEMENT_ACC,
        TRAINING_TIME,
        TESTING_TIME,
        str(report_path),
    )


if __name__ == "__main__":
    main()
