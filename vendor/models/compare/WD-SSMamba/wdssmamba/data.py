import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.io as sio
import torch
from torch.utils.data import Dataset

from .paper_protocol import PAPER_PROTOCOLS


DEFAULT_DATA_ROOT = os.environ.get(
    "WDSSMAMBA_DATA_ROOT",
    "/data2/lzj/lab/Mamba_test/dataset",
)
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
DEFAULT_OFFICIAL_SPLIT_ROOT = os.environ.get(
    "WDSSMAMBA_OFFICIAL_SPLIT_ROOT",
    os.path.join(REPO_ROOT, "official_splits"),
)


DATASET_CONFIGS: Dict[str, Dict[str, Sequence[str]]] = {
    "PaviaU": {
        "folder": ["PaviaU"],
        "image_files": ["PaviaU.mat"],
        "label_files": ["PaviaU_gt.mat"],
        "image_keys": ["paviaU", "PaviaU"],
        "label_keys": ["paviaU_gt", "PaviaU_gt"],
    },
    "WHU-Hi-LongKou": {
        "folder": ["WHU-Hi-LongKou"],
        "image_files": ["WHU_Hi_LongKou.mat"],
        "label_files": ["WHU_Hi_LongKou_gt.mat"],
        "image_keys": ["WHU_Hi_LongKou"],
        "label_keys": ["WHU_Hi_LongKou_gt"],
    },
    "WHU-Hi-HongHu": {
        "folder": ["WHU-Hi-HongHu"],
        "image_files": ["WHU_Hi_HongHu.mat"],
        "label_files": ["WHU_Hi_HongHu_gt.mat"],
        "image_keys": ["WHU_Hi_HongHu"],
        "label_keys": ["WHU_Hi_HongHu_gt"],
    },
    "Houston": {
        "folder": ["Houston"],
        "image_files": ["Houston.mat", "2013_IEEE_GRSS_DF_Contest_CASI_349_1905_144.mat"],
        "label_files": ["Houston_GT.mat"],
        "image_keys": ["Houston", "hsi", "CASI", "ans"],
        "label_keys": ["Houston_GT"],
    },
}

WHU_PAPER_SPLIT_CONFIGS: Dict[str, Dict[str, object]] = {
    "WHU-Hi-LongKou": {
        "folder": "WHU-Hi-LongKou",
        "split_dir": "Training samples and test samples",
        "source_train_count": 100,
    },
    "WHU-Hi-HongHu": {
        "folder": "WHU-Hi-HongHu",
        "split_dir": "Training samples and test samples",
        "source_train_count": 100,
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


def _load_mat_variable(file_path: str, candidate_keys: Sequence[str]) -> np.ndarray:
    data = sio.loadmat(file_path)
    for key in candidate_keys:
        if key in data:
            return np.asarray(data[key])
    available = [key for key in data.keys() if not key.startswith("__")]
    raise KeyError(f"Could not find any of {candidate_keys} in {file_path}. Available keys: {available}")


def _find_existing_file(root: str, folder_names: Sequence[str], file_names: Sequence[str]) -> str:
    for folder_name in folder_names:
        folder_path = os.path.join(root, folder_name)
        for file_name in file_names:
            candidate = os.path.join(folder_path, file_name)
            if os.path.exists(candidate):
                return candidate
    raise FileNotFoundError(f"Missing expected files under {root}: {file_names}")


def _find_existing_path(candidates: Sequence[str], description: str) -> str:
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(f"Could not find {description}. Checked: {list(candidates)}")


def _load_single_mat_variable(file_path: str) -> np.ndarray:
    data = sio.loadmat(file_path)
    keys = [key for key in data.keys() if not key.startswith("__")]
    if len(keys) != 1:
        raise KeyError(f"Expected exactly one variable in {file_path}, but found {keys}")
    return np.asarray(data[keys[0]])


def _coords_and_labels_from_label_map(label_map: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    coords = np.argwhere(label_map > 0).astype(np.int64)
    labels = label_map[coords[:, 0], coords[:, 1]].astype(np.int64) - 1
    return coords, labels


def load_dataset(dataset_name: str, data_root: str = DEFAULT_DATA_ROOT) -> Tuple[np.ndarray, np.ndarray]:
    if dataset_name not in DATASET_CONFIGS:
        raise ValueError(f"Unsupported dataset: {dataset_name}")
    config = DATASET_CONFIGS[dataset_name]
    image_path = _find_existing_file(data_root, config["folder"], config["image_files"])
    label_path = _find_existing_file(data_root, config["folder"], config["label_files"])
    cube = _load_mat_variable(image_path, config["image_keys"]).astype(np.float32)
    gt = _load_mat_variable(label_path, config["label_keys"]).astype(np.int64)
    return cube, gt


def normalize_cube(cube: np.ndarray) -> np.ndarray:
    cube = cube.astype(np.float32)
    band_min = cube.min(axis=(0, 1), keepdims=True)
    band_max = cube.max(axis=(0, 1), keepdims=True)
    scale = np.maximum(band_max - band_min, 1e-6)
    return (cube - band_min) / scale


def _append_roi_block(
    coords_parts: List[np.ndarray],
    label_parts: List[np.ndarray],
    coords_buffer: List[Tuple[int, int]],
    class_index: int,
):
    coords = np.asarray(coords_buffer, dtype=np.int64)
    coords_parts.append(coords)
    label_parts.append(np.full(coords.shape[0], class_index, dtype=np.int64))


def _load_envi_roi_txt(file_path: str, shape: Tuple[int, int]) -> Tuple[np.ndarray, np.ndarray]:
    coords_parts: List[np.ndarray] = []
    label_parts: List[np.ndarray] = []
    coords_buffer: List[Tuple[int, int]] = []
    class_index = 0

    with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith(";"):
                continue

            fields = line.split()
            if len(fields) < 3:
                continue

            point_index, x_coord, y_coord = map(int, fields[:3])
            if point_index == 1 and coords_buffer:
                _append_roi_block(coords_parts, label_parts, coords_buffer, class_index)
                class_index += 1
                coords_buffer = []

            row = y_coord - 1
            col = x_coord - 1
            if not (0 <= row < shape[0] and 0 <= col < shape[1]):
                raise ValueError(
                    f"ROI coordinate ({x_coord}, {y_coord}) from {file_path} falls outside shape {shape}."
                )
            coords_buffer.append((row, col))

    if coords_buffer:
        _append_roi_block(coords_parts, label_parts, coords_buffer, class_index)

    if not coords_parts:
        raise ValueError(f"No ROI samples were parsed from {file_path}.")

    return np.concatenate(coords_parts, axis=0), np.concatenate(label_parts, axis=0)


def _validate_split_against_gt(split_name: str, coords: np.ndarray, labels: np.ndarray, gt: np.ndarray):
    if coords.size == 0:
        raise ValueError(f"{split_name} split is empty.")
    expected = labels + 1
    actual = gt[coords[:, 0], coords[:, 1]]
    mismatches = int(np.count_nonzero(actual != expected))
    if mismatches:
        raise ValueError(
            f"{split_name} split has {mismatches} label mismatches against the dataset GT map. "
            "Check the split files and coordinate convention."
        )


def _load_houston_official_source_splits(
    gt: np.ndarray,
    data_root: str = DEFAULT_DATA_ROOT,
    split_root: Optional[str] = None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    candidate_dirs: List[str] = []
    for root in [split_root, os.path.join(data_root, "Houston"), os.path.join(DEFAULT_OFFICIAL_SPLIT_ROOT, "Houston")]:
        if not root:
            continue
        root_path = os.path.abspath(root)
        if root_path not in candidate_dirs:
            candidate_dirs.append(root_path)
        houston_subdir = os.path.join(root_path, "Houston")
        if houston_subdir not in candidate_dirs:
            candidate_dirs.append(houston_subdir)

    train_path = _find_existing_path(
        [os.path.join(directory, "2013_IEEE_GRSS_DF_Contest_Samples_TR.txt") for directory in candidate_dirs],
        "Houston official training split file",
    )
    test_path = _find_existing_path(
        [os.path.join(directory, "2013_IEEE_GRSS_DF_Contest_Samples_VA.txt") for directory in candidate_dirs],
        "Houston official validation/test split file",
    )

    train_coords, train_labels = _load_envi_roi_txt(train_path, tuple(gt.shape))
    test_coords, test_labels = _load_envi_roi_txt(test_path, tuple(gt.shape))

    _validate_split_against_gt("Houston official train", train_coords, train_labels, gt)
    _validate_split_against_gt("Houston official test", test_coords, test_labels, gt)

    train_mask = np.zeros_like(gt, dtype=bool)
    test_mask = np.zeros_like(gt, dtype=bool)
    train_mask[train_coords[:, 0], train_coords[:, 1]] = True
    test_mask[test_coords[:, 0], test_coords[:, 1]] = True

    if np.any(train_mask & test_mask):
        raise ValueError("Houston official train/test splits overlap.")
    if not np.array_equal(train_mask | test_mask, gt > 0):
        raise ValueError("Houston official train/test splits do not reconstruct Houston_GT.mat.")

    return train_coords, train_labels, test_coords, test_labels


def build_houston_official_split(
    gt: np.ndarray,
    data_root: str = DEFAULT_DATA_ROOT,
    split_root: Optional[str] = None,
) -> SplitData:
    train_coords, train_labels, test_coords, test_labels = _load_houston_official_source_splits(
        gt,
        data_root=data_root,
        split_root=split_root,
    )

    # The official Houston 2013 benchmark ships train/test only.
    # We reuse the official training labels as the checkpoint-selection split
    # so evaluation still happens strictly on the official test labels.
    return SplitData(
        train_coords=train_coords,
        train_labels=train_labels,
        val_coords=train_coords.copy(),
        val_labels=train_labels.copy(),
        test_coords=test_coords,
        test_labels=test_labels,
    )


def build_houston_official_paper_split(
    gt: np.ndarray,
    seed: int,
    data_root: str = DEFAULT_DATA_ROOT,
    split_root: Optional[str] = None,
) -> SplitData:
    train_coords_all, train_labels_all, test_coords_all, test_labels_all = _load_houston_official_source_splits(
        gt,
        data_root=data_root,
        split_root=split_root,
    )
    protocol = PAPER_PROTOCOLS["Houston"]
    rng = np.random.default_rng(seed)

    train_coords: List[np.ndarray] = []
    val_coords: List[np.ndarray] = []
    test_coords: List[np.ndarray] = []
    train_labels: List[np.ndarray] = []
    val_labels: List[np.ndarray] = []
    test_labels: List[np.ndarray] = []

    for class_index, (train_count, val_count, test_count) in enumerate(
        zip(protocol.train_counts, protocol.val_counts, protocol.test_counts)
    ):
        train_candidates = train_coords_all[train_labels_all == class_index].copy()
        test_candidates = test_coords_all[test_labels_all == class_index].copy()
        rng.shuffle(train_candidates)
        rng.shuffle(test_candidates)

        required_test_count = val_count + test_count
        if train_candidates.shape[0] < train_count:
            raise ValueError(
                f"Houston official train class {class_index + 1} has only {train_candidates.shape[0]} samples, "
                f"but the paper protocol requires {train_count}."
            )
        if test_candidates.shape[0] != required_test_count:
            raise ValueError(
                f"Houston official test class {class_index + 1} has {test_candidates.shape[0]} samples, "
                f"but the paper protocol requires val {val_count} + test {test_count} = {required_test_count}."
            )

        train_part = train_candidates[:train_count]
        val_part = test_candidates[:val_count]
        test_part = test_candidates[val_count:val_count + test_count]

        train_coords.append(train_part)
        val_coords.append(val_part)
        test_coords.append(test_part)
        train_labels.append(np.full(train_part.shape[0], class_index, dtype=np.int64))
        val_labels.append(np.full(val_part.shape[0], class_index, dtype=np.int64))
        test_labels.append(np.full(test_part.shape[0], class_index, dtype=np.int64))

    return SplitData(
        train_coords=np.concatenate(train_coords, axis=0),
        train_labels=np.concatenate(train_labels, axis=0),
        val_coords=np.concatenate(val_coords, axis=0),
        val_labels=np.concatenate(val_labels, axis=0),
        test_coords=np.concatenate(test_coords, axis=0),
        test_labels=np.concatenate(test_labels, axis=0),
    )


def build_whu_paper_split(dataset_name: str, gt: np.ndarray, seed: int, data_root: str = DEFAULT_DATA_ROOT) -> SplitData:
    if dataset_name not in WHU_PAPER_SPLIT_CONFIGS:
        raise ValueError(f"No WHU paper split config registered for {dataset_name}")

    protocol = PAPER_PROTOCOLS[dataset_name]
    config = WHU_PAPER_SPLIT_CONFIGS[dataset_name]
    split_dir = os.path.join(data_root, str(config["folder"]), str(config["split_dir"]))
    source_train_count = int(config["source_train_count"])
    train_path = os.path.join(split_dir, f"Train{source_train_count}.mat")
    test_path = os.path.join(split_dir, f"Test{source_train_count}.mat")
    train_map = _load_single_mat_variable(train_path).astype(np.int64)
    test_map = _load_single_mat_variable(test_path).astype(np.int64)
    if train_map.shape != gt.shape or test_map.shape != gt.shape:
        raise ValueError(
            f"{dataset_name} official sample maps do not match GT shape {gt.shape}: "
            f"train {train_map.shape}, test {test_map.shape}"
        )

    train_coords_all, train_labels_all = _coords_and_labels_from_label_map(train_map)
    test_coords_all, test_labels_all = _coords_and_labels_from_label_map(test_map)
    _validate_split_against_gt(f"{dataset_name} official Train{source_train_count}", train_coords_all, train_labels_all, gt)
    _validate_split_against_gt(f"{dataset_name} official Test{source_train_count}", test_coords_all, test_labels_all, gt)

    train_mask = np.zeros_like(gt, dtype=bool)
    test_mask = np.zeros_like(gt, dtype=bool)
    train_mask[train_coords_all[:, 0], train_coords_all[:, 1]] = True
    test_mask[test_coords_all[:, 0], test_coords_all[:, 1]] = True
    if np.any(train_mask & test_mask):
        raise ValueError(f"{dataset_name} official Train{source_train_count}/Test{source_train_count} overlap.")

    rng = np.random.default_rng(seed)
    train_coords: List[np.ndarray] = []
    val_coords: List[np.ndarray] = []
    test_coords: List[np.ndarray] = []
    train_labels: List[np.ndarray] = []
    val_labels: List[np.ndarray] = []
    test_labels: List[np.ndarray] = []

    for class_id, (train_count, val_count, test_count) in enumerate(
        zip(protocol.train_counts, protocol.val_counts, protocol.test_counts),
        start=1,
    ):
        train_candidates = np.argwhere(train_map == class_id)
        test_candidates = np.argwhere(test_map == class_id)
        rng.shuffle(train_candidates)
        rng.shuffle(test_candidates)

        if train_candidates.shape[0] < train_count:
            raise ValueError(
                f"{dataset_name} class {class_id} official Train{source_train_count} has only "
                f"{train_candidates.shape[0]} samples, but {train_count} are required."
            )
        if test_candidates.shape[0] < val_count:
            raise ValueError(
                f"{dataset_name} class {class_id} official Test{source_train_count} has only "
                f"{test_candidates.shape[0]} samples, but {val_count} validation samples are required."
            )

        available_test_count = test_candidates.shape[0] - val_count
        effective_test_count = test_count
        if available_test_count < test_count:
            shortage = test_count - available_test_count
            if dataset_name == "WHU-Hi-LongKou" and class_id == 9 and shortage == 10:
                effective_test_count = available_test_count
            else:
                raise ValueError(
                    f"{dataset_name} class {class_id} official Test{source_train_count} provides "
                    f"{test_candidates.shape[0]} samples, but the paper split requires val {val_count} + "
                    f"test {test_count}."
                )

        train_part = train_candidates[:train_count]
        val_part = test_candidates[:val_count]
        test_part = test_candidates[val_count:val_count + effective_test_count]

        label_value = class_id - 1
        train_coords.append(train_part)
        val_coords.append(val_part)
        test_coords.append(test_part)
        train_labels.append(np.full(train_part.shape[0], label_value, dtype=np.int64))
        val_labels.append(np.full(val_part.shape[0], label_value, dtype=np.int64))
        test_labels.append(np.full(test_part.shape[0], label_value, dtype=np.int64))

    if dataset_name == "WHU-Hi-LongKou":
        requested_total = int(sum(protocol.test_counts))
        actual_total = int(sum(part.shape[0] for part in test_coords))
        if actual_total != requested_total:
            print(
                "Note: WHU-Hi-LongKou official Test100 is short by 10 class-9 pixels versus Table II; "
                f"using {actual_total} test samples from the provided official files."
            )

    return SplitData(
        train_coords=np.concatenate(train_coords, axis=0),
        train_labels=np.concatenate(train_labels, axis=0),
        val_coords=np.concatenate(val_coords, axis=0),
        val_labels=np.concatenate(val_labels, axis=0),
        test_coords=np.concatenate(test_coords, axis=0),
        test_labels=np.concatenate(test_labels, axis=0),
    )


def build_paper_split(dataset_name: str, gt: np.ndarray, seed: int, data_root: str = DEFAULT_DATA_ROOT) -> SplitData:
    if dataset_name not in PAPER_PROTOCOLS:
        raise ValueError(f"No paper protocol registered for {dataset_name}")
    if dataset_name in WHU_PAPER_SPLIT_CONFIGS:
        return build_whu_paper_split(dataset_name, gt, seed, data_root=data_root)
    protocol = PAPER_PROTOCOLS[dataset_name]
    rng = np.random.default_rng(seed)

    train_coords: List[np.ndarray] = []
    val_coords: List[np.ndarray] = []
    test_coords: List[np.ndarray] = []
    train_labels: List[np.ndarray] = []
    val_labels: List[np.ndarray] = []
    test_labels: List[np.ndarray] = []

    for class_id, (train_count, val_count, test_count) in enumerate(
        zip(protocol.train_counts, protocol.val_counts, protocol.test_counts),
        start=1,
    ):
        coords = np.argwhere(gt == class_id)
        rng.shuffle(coords)
        required = train_count + val_count + test_count
        if coords.shape[0] < required:
            raise ValueError(
                f"Class {class_id} in {dataset_name} has only {coords.shape[0]} labeled pixels, "
                f"but the paper protocol requires {required}."
            )

        train_part = coords[:train_count]
        val_part = coords[train_count:train_count + val_count]
        test_part = coords[train_count + val_count:required]

        label_value = class_id - 1
        train_coords.append(train_part)
        val_coords.append(val_part)
        test_coords.append(test_part)
        train_labels.append(np.full(train_count, label_value, dtype=np.int64))
        val_labels.append(np.full(val_count, label_value, dtype=np.int64))
        test_labels.append(np.full(test_count, label_value, dtype=np.int64))

    return SplitData(
        train_coords=np.concatenate(train_coords, axis=0),
        train_labels=np.concatenate(train_labels, axis=0),
        val_coords=np.concatenate(val_coords, axis=0),
        val_labels=np.concatenate(val_labels, axis=0),
        test_coords=np.concatenate(test_coords, axis=0),
        test_labels=np.concatenate(test_labels, axis=0),
    )


def _patch_padding(patch_size: int) -> Tuple[int, int]:
    if patch_size % 2 == 0:
        return patch_size // 2 - 1, patch_size // 2
    half = patch_size // 2
    return half, half


class PatchExtractor:
    def __init__(self, cube: np.ndarray, patch_size: int):
        self.patch_size = patch_size
        pad_before, pad_after = _patch_padding(patch_size)
        self.cube = np.pad(
            cube,
            ((pad_before, pad_after), (pad_before, pad_after), (0, 0)),
            mode="reflect",
        )

    def extract(self, row: int, col: int) -> np.ndarray:
        patch = self.cube[row:row + self.patch_size, col:col + self.patch_size, :]
        patch = np.transpose(patch, (2, 0, 1))
        return np.ascontiguousarray(patch, dtype=np.float32)


def _apply_dihedral_transform(patch: np.ndarray, index: int) -> np.ndarray:
    transformed = patch
    if index >= 4:
        transformed = transformed[:, :, ::-1]
    transformed = np.rot90(transformed, k=index % 4, axes=(1, 2))
    return np.ascontiguousarray(transformed, dtype=np.float32)


class PatchDataset(Dataset):
    def __init__(
        self,
        extractor: PatchExtractor,
        coords: np.ndarray,
        labels: np.ndarray,
        augment: bool = False,
    ):
        self.extractor = extractor
        self.coords = coords.astype(np.int64)
        self.labels = labels.astype(np.int64)
        self.augment = augment
        self.augment_factor = 8 if augment else 1

    def __len__(self) -> int:
        return self.coords.shape[0] * self.augment_factor

    def __getitem__(self, index: int):
        sample_index = index // self.augment_factor
        aug_index = index % self.augment_factor
        row, col = self.coords[sample_index]
        patch = self.extractor.extract(int(row), int(col))
        if self.augment:
            patch = _apply_dihedral_transform(patch, aug_index)
        label = int(self.labels[sample_index])
        return torch.from_numpy(patch), torch.tensor(label, dtype=torch.long)
