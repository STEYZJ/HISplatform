from typing import Optional, Tuple

import numpy as np

from .data import DEFAULT_DATA_ROOT, DEFAULT_PATCH_SIZE, PatchExtractor, load_dataset, normalize_cube
from .splits import SplitData, build_unified_split, split_to_masks


def load_legacy_split_masks(
    dataset_name: str,
    data_root: str = DEFAULT_DATA_ROOT,
    split_mode: str = "auto",
    train_count_per_class: Optional[int] = None,
    sample_size: Optional[int] = None,
    seed: int = 3407,
    val_ratio: float = 0.0,
    use_train_as_val: bool = True,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, SplitData]:
    cube, gt = load_dataset(dataset_name, data_root)
    cube = normalize_cube(cube)
    split = build_unified_split(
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
    train_mask, _, test_mask = split_to_masks(split, gt.shape, one_based_labels=True)
    return cube, gt, train_mask, test_mask, split


def coords_to_flat_indices(coords: np.ndarray, width: int) -> np.ndarray:
    coords = np.asarray(coords, dtype=np.int64)
    if coords.size == 0:
        return np.empty((0,), dtype=np.int64)
    return coords[:, 0] * int(width) + coords[:, 1]


def flat_indices_from_coords(coords: np.ndarray, shape: Tuple[int, int]) -> np.ndarray:
    return coords_to_flat_indices(coords, shape[1])


def extract_patch_matrix(cube: np.ndarray, coords: np.ndarray, patch_size: int = DEFAULT_PATCH_SIZE) -> np.ndarray:
    extractor = PatchExtractor(cube, patch_size=patch_size)
    patches = []
    for row, col in coords.astype(np.int64):
        patch_chw = extractor.extract(int(row), int(col))
        patches.append(np.transpose(patch_chw, (1, 2, 0)).reshape(-1))
    if not patches:
        return np.empty((0, patch_size * patch_size * cube.shape[-1]), dtype=np.float32)
    return np.asarray(patches, dtype=np.float32)


def extract_center_spectra(cube: np.ndarray, coords: np.ndarray) -> np.ndarray:
    coords = coords.astype(np.int64)
    if coords.size == 0:
        return np.empty((0, cube.shape[-1]), dtype=np.float32)
    return cube[coords[:, 0], coords[:, 1], :].astype(np.float32, copy=False)
