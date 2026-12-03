import os
import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.io as sio
import torch
from sklearn.decomposition import PCA
from torch.utils.data import Dataset


DEFAULT_DATA_ROOT = os.environ.get("HSI_DATA_ROOT", "/data2/lzj/lab/Mamba_test/dataset")


DATASET_CONFIGS: Dict[str, Dict[str, Sequence[str]]] = {
    "PaviaU": {
        "folder": ["PaviaU"],
        "image_files": ["PaviaU.mat"],
        "label_files": ["PaviaU_gt.mat"],
        "image_keys": ["paviaU", "PaviaU"],
        "label_keys": ["paviaU_gt", "PaviaU_gt"],
        "class_names": [
            "Asphalt", "Meadows", "Gravel", "Trees", "Painted metal sheets",
            "Bare soil", "Bitumen", "Self-blocking bricks", "Shadows",
        ],
    },
    "Indian_pines": {
        "folder": ["Indian_pines", "IndianPines"],
        "image_files": ["Indian_pines_corrected.mat", "Indian_pines.mat"],
        "label_files": ["Indian_pines_gt.mat"],
        "image_keys": ["indian_pines_corrected", "indian_pines", "Indian_pines"],
        "label_keys": ["indian_pines_gt", "Indian_pines_gt"],
        "class_names": [
            "Alfalfa", "Corn-notill", "Corn-mintill", "Corn", "Grass-pasture",
            "Grass-trees", "Grass-pasture-mowed", "Hay-windrowed", "Oats",
            "Soybean-notill", "Soybean-mintill", "Soybean-clean", "Wheat",
            "Woods", "Buildings-Grass-Trees-Drives", "Stone-Steel-Towers",
        ],
    },
    "Salinas": {
        "folder": ["Salinas"],
        "image_files": ["Salinas_corrected.mat", "Salinas.mat"],
        "label_files": ["Salinas_gt.mat"],
        "image_keys": ["salinas_corrected", "salinas", "Salinas"],
        "label_keys": ["salinas_gt", "Salinas_gt"],
        "class_names": [
            "Broccoli green weeds 1", "Broccoli green weeds 2", "Fallow",
            "Fallow rough plow", "Fallow smooth", "Stubble", "Celery",
            "Grapes untrained", "Soil vineyard develop", "Corn senesced green weeds",
            "Lettuce romaine 4wk", "Lettuce romaine 5wk", "Lettuce romaine 6wk",
            "Lettuce romaine 7wk", "Vineyard untrained", "Vineyard vertical trellis",
        ],
    },
    "KSC": {
        "folder": ["KSC"],
        "image_files": ["KSC.mat"],
        "label_files": ["KSC_gt.mat"],
        "image_keys": ["KSC", "ksc"],
        "label_keys": ["KSC_gt", "ksc_gt"],
    },
    "Botswana": {
        "folder": ["Botswana"],
        "image_files": ["Botswana.mat"],
        "label_files": ["Botswana_gt.mat"],
        "image_keys": ["Botswana", "Botswana_corrected"],
        "label_keys": ["Botswana_gt"],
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
    "WHU-Hi-HanChuan": {
        "folder": ["WHU-Hi-HanChuan"],
        "image_files": ["WHU_Hi_HanChuan.mat"],
        "label_files": ["WHU_Hi_HanChuan_gt.mat"],
        "image_keys": ["WHU_Hi_HanChuan"],
        "label_keys": ["WHU_Hi_HanChuan_gt"],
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


def set_seed(seed: int):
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


def load_dataset(dataset_name: str, data_root: str = DEFAULT_DATA_ROOT) -> Tuple[np.ndarray, np.ndarray]:
    if dataset_name not in DATASET_CONFIGS:
        raise ValueError(f"Unsupported dataset: {dataset_name}. Choices: {sorted(DATASET_CONFIGS)}")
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


def coords_and_labels(gt: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    coords = np.argwhere(gt > 0).astype(np.int64)
    labels = gt[coords[:, 0], coords[:, 1]].astype(np.int64) - 1
    return coords, labels


def build_random_split(
    gt: np.ndarray,
    seed: int,
    train_samples_per_class: int = 10,
    val_samples_per_class: int = 5,
    train_ratio: Optional[float] = None,
    val_ratio: float = 0.1,
    test_ratio: Optional[float] = None,
) -> SplitData:
    rng = np.random.default_rng(seed)
    train_coords: List[np.ndarray] = []
    val_coords: List[np.ndarray] = []
    test_coords: List[np.ndarray] = []
    train_labels: List[np.ndarray] = []
    val_labels: List[np.ndarray] = []
    test_labels: List[np.ndarray] = []

    for class_id in range(1, int(gt.max()) + 1):
        coords = np.argwhere(gt == class_id)
        if coords.size == 0:
            continue
        rng.shuffle(coords)
        total = coords.shape[0]
        if train_ratio is not None:
            n_train = max(1, int(round(total * train_ratio)))
            n_val = max(1, int(round(total * val_ratio)))
        else:
            n_train = min(train_samples_per_class, max(1, total - 2))
            n_val = min(val_samples_per_class, max(1, total - n_train - 1))
        if test_ratio is not None:
            n_test = max(1, int(round(total * test_ratio)))
        else:
            n_test = total - n_train - n_val
        if n_train + n_val + n_test > total:
            n_test = max(1, total - n_train - n_val)
        label = class_id - 1
        train_coords.append(coords[:n_train])
        val_coords.append(coords[n_train:n_train + n_val])
        test_coords.append(coords[n_train + n_val:n_train + n_val + n_test])
        train_labels.append(np.full(n_train, label, dtype=np.int64))
        val_labels.append(np.full(n_val, label, dtype=np.int64))
        test_labels.append(np.full(n_test, label, dtype=np.int64))

    return SplitData(
        train_coords=np.concatenate(train_coords, axis=0),
        train_labels=np.concatenate(train_labels, axis=0),
        val_coords=np.concatenate(val_coords, axis=0),
        val_labels=np.concatenate(val_labels, axis=0),
        test_coords=np.concatenate(test_coords, axis=0),
        test_labels=np.concatenate(test_labels, axis=0),
    )


def limit_split(split: SplitData, max_train: int = 0, max_val: int = 0, max_test: int = 0, seed: int = 0) -> SplitData:
    rng = np.random.default_rng(seed)

    def take(coords: np.ndarray, labels: np.ndarray, limit: int):
        if limit <= 0 or labels.shape[0] <= limit:
            return coords, labels
        indices = rng.choice(labels.shape[0], size=limit, replace=False)
        return coords[indices], labels[indices]

    train_coords, train_labels = take(split.train_coords, split.train_labels, max_train)
    val_coords, val_labels = take(split.val_coords, split.val_labels, max_val)
    test_coords, test_labels = take(split.test_coords, split.test_labels, max_test)
    return SplitData(train_coords, train_labels, val_coords, val_labels, test_coords, test_labels)


def _patch_padding(patch_size: int) -> Tuple[int, int]:
    if patch_size % 2 == 0:
        return patch_size // 2 - 1, patch_size // 2
    half = patch_size // 2
    return half, half


class PatchExtractor:
    def __init__(self, cube: np.ndarray, patch_size: int):
        self.patch_size = patch_size
        before, after = _patch_padding(patch_size)
        self.cube = np.pad(cube, ((before, after), (before, after), (0, 0)), mode="reflect")

    def extract(self, row: int, col: int) -> np.ndarray:
        patch = self.cube[row:row + self.patch_size, col:col + self.patch_size, :]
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
    def __init__(self, cube: np.ndarray, gt: np.ndarray, split: SplitData):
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
    names = DATASET_CONFIGS.get(dataset_name, {}).get("class_names")
    if names and len(names) >= num_classes:
        return list(names[:num_classes])
    return [f"class_{idx + 1}" for idx in range(num_classes)]
