import os
import random
from typing import Dict, List, Sequence, Tuple

import numpy as np
import scipy.io as sio
import torch
from sklearn.decomposition import PCA
from torch.utils.data import Dataset


DEFAULT_DATA_ROOT = os.environ.get("HSI_DATA_ROOT", "/data2/lzj/lab/Mamba_test/dataset")
DEFAULT_PATCH_SIZE = 13
REQUESTED_DATASETS = ("Botswana", "PaviaU", "KSC", "WHU-Hi-LongKou")


DATASET_CONFIGS: Dict[str, Dict[str, object]] = {
    "Botswana": {
        "folder": ("Botswana",),
        "image_files": ("Botswana.mat",),
        "label_files": ("Botswana_gt.mat",),
        "image_keys": ("Botswana", "Botswana_corrected"),
        "label_keys": ("Botswana_gt",),
    },
    "PaviaU": {
        "folder": ("PaviaU",),
        "image_files": ("PaviaU.mat",),
        "label_files": ("PaviaU_gt.mat",),
        "image_keys": ("paviaU", "PaviaU"),
        "label_keys": ("paviaU_gt", "PaviaU_gt"),
        "class_names": (
            "Asphalt",
            "Meadows",
            "Gravel",
            "Trees",
            "Painted metal sheets",
            "Bare soil",
            "Bitumen",
            "Self-blocking bricks",
            "Shadows",
        ),
    },
    "KSC": {
        "folder": ("KSC",),
        "image_files": ("KSC.mat",),
        "label_files": ("KSC_gt.mat",),
        "image_keys": ("KSC", "ksc"),
        "label_keys": ("KSC_gt", "ksc_gt"),
    },
    "WHU-Hi-LongKou": {
        "folder": ("WHU-Hi-LongKou",),
        "image_files": ("WHU_Hi_LongKou.mat",),
        "label_files": ("WHU_Hi_LongKou_gt.mat",),
        "image_keys": ("WHU_Hi_LongKou",),
        "label_keys": ("WHU_Hi_LongKou_gt",),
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
}

DATASET_ALIASES = {
    "botswana": "Botswana",
    "ksc": "KSC",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "pavia-u": "PaviaU",
    "paviauniversity": "PaviaU",
    "longkou": "WHU-Hi-LongKou",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "whuhilongkou": "WHU-Hi-LongKou",
    "whu_hi_longkou": "WHU-Hi-LongKou",
}


def normalize_dataset_name(dataset_name: str) -> str:
    key = dataset_name.strip()
    normalized_key = key.lower().replace(" ", "")
    normalized = DATASET_ALIASES.get(normalized_key, key)
    if normalized not in DATASET_CONFIGS:
        raise ValueError(f"Unsupported dataset: {dataset_name}. Choices: {list(REQUESTED_DATASETS)}")
    return normalized


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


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


def dataset_dir(dataset_name: str, data_root: str = DEFAULT_DATA_ROOT) -> str:
    dataset_name = normalize_dataset_name(dataset_name)
    config = DATASET_CONFIGS[dataset_name]
    for folder_name in config["folder"]:
        candidate = os.path.join(data_root, folder_name)
        if os.path.isdir(candidate):
            return candidate
    return os.path.join(data_root, config["folder"][0])


def load_dataset(dataset_name: str, data_root: str = DEFAULT_DATA_ROOT) -> Tuple[np.ndarray, np.ndarray]:
    dataset_name = normalize_dataset_name(dataset_name)
    config = DATASET_CONFIGS[dataset_name]
    image_path = _find_existing_file(data_root, config["folder"], config["image_files"])
    label_path = _find_existing_file(data_root, config["folder"], config["label_files"])
    cube = _load_mat_variable(image_path, config["image_keys"]).astype(np.float32)
    gt = _load_mat_variable(label_path, config["label_keys"]).astype(np.int64)
    if cube.ndim != 3 or gt.ndim != 2:
        raise ValueError(f"Expected cube HxWxC and gt HxW, got {cube.shape} and {gt.shape}")
    if cube.shape[:2] != gt.shape:
        raise ValueError(f"Cube and GT spatial shapes differ: {cube.shape[:2]} vs {gt.shape}")
    return cube, gt


def normalize_cube(cube: np.ndarray) -> np.ndarray:
    cube = cube.astype(np.float32)
    band_min = cube.min(axis=(0, 1), keepdims=True)
    band_max = cube.max(axis=(0, 1), keepdims=True)
    return (cube - band_min) / np.maximum(band_max - band_min, 1e-6)


def apply_pca(cube: np.ndarray, components: int, seed: int = 0) -> np.ndarray:
    if components <= 0 or components >= cube.shape[-1]:
        return cube.astype(np.float32)
    h, w, c = cube.shape
    flat = cube.reshape(-1, c)
    pca = PCA(n_components=components, whiten=True, random_state=seed)
    reduced = pca.fit_transform(flat).reshape(h, w, components)
    return reduced.astype(np.float32)


def _patch_padding(patch_size: int) -> Tuple[int, int]:
    if patch_size <= 0:
        raise ValueError("patch_size must be positive")
    if patch_size % 2 == 0:
        return patch_size // 2 - 1, patch_size // 2
    half = patch_size // 2
    return half, half


class PatchExtractor:
    def __init__(self, cube: np.ndarray, patch_size: int = DEFAULT_PATCH_SIZE):
        self.patch_size = int(patch_size)
        before, after = _patch_padding(self.patch_size)
        self.cube = np.pad(cube, ((before, after), (before, after), (0, 0)), mode="reflect")

    def extract(self, row: int, col: int) -> np.ndarray:
        patch = self.cube[row : row + self.patch_size, col : col + self.patch_size, :]
        return np.ascontiguousarray(np.transpose(patch, (2, 0, 1)), dtype=np.float32)


def _apply_dihedral_transform(patch: np.ndarray, index: int) -> np.ndarray:
    transformed = patch
    if index >= 4:
        transformed = transformed[:, :, ::-1]
    transformed = np.rot90(transformed, k=index % 4, axes=(1, 2))
    return np.ascontiguousarray(transformed, dtype=np.float32)


class PatchDataset(Dataset):
    def __init__(self, extractor: PatchExtractor, coords: np.ndarray, labels: np.ndarray, augment: bool = False):
        self.extractor = extractor
        self.coords = coords.astype(np.int64)
        self.labels = labels.astype(np.int64)
        self.augment = augment
        self.augment_factor = 8 if augment else 1

    def __len__(self) -> int:
        return self.labels.shape[0] * self.augment_factor

    def __getitem__(self, index: int):
        sample_index = index // self.augment_factor
        aug_index = index % self.augment_factor
        row, col = self.coords[sample_index]
        patch = self.extractor.extract(int(row), int(col))
        if self.augment:
            patch = _apply_dihedral_transform(patch, aug_index)
        return torch.from_numpy(patch), torch.tensor(int(self.labels[sample_index]), dtype=torch.long)


class FullImageDataset:
    def __init__(self, cube: np.ndarray, gt: np.ndarray, split):
        self.cube = cube
        self.gt = gt
        self.split = split
        self.num_classes = int(gt.max())

    def label_vector(self) -> torch.Tensor:
        labels = self.gt.reshape(-1).astype(np.int64) - 1
        labels[labels < 0] = -100
        return torch.from_numpy(labels)

    def mask(self, coords: np.ndarray) -> torch.Tensor:
        mask = np.zeros(self.gt.shape, dtype=bool)
        mask[coords[:, 0], coords[:, 1]] = True
        return torch.from_numpy(mask.reshape(-1))


def dataset_class_names(dataset_name: str, num_classes: int) -> List[str]:
    dataset_name = normalize_dataset_name(dataset_name)
    names = DATASET_CONFIGS.get(dataset_name, {}).get("class_names")
    if names and len(names) >= num_classes:
        return list(names[:num_classes])
    return [f"class_{idx + 1}" for idx in range(num_classes)]
