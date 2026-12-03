from __future__ import annotations

import numpy as np
import torch
from sklearn.decomposition import PCA
from torch.utils.data import DataLoader, Dataset


def normalize_cube_minmax(cube: np.ndarray) -> np.ndarray:
    cube = np.asarray(cube, dtype=np.float32)
    flat = cube.reshape(-1, cube.shape[-1])
    mins = np.nanmin(flat, axis=0)
    maxs = np.nanmax(flat, axis=0)
    span = maxs - mins
    span[span <= 1e-8] = 1.0
    out = (cube - mins.reshape(1, 1, -1)) / span.reshape(1, 1, -1)
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def apply_pca(cube: np.ndarray, components: int, seed: int = 42) -> np.ndarray:
    components = int(components or 0)
    if components <= 0:
        return cube
    h, w, b = cube.shape
    components = min(components, b)
    flat = cube.reshape(-1, b)
    pca = PCA(n_components=components, whiten=True, random_state=seed)
    transformed = pca.fit_transform(flat).astype(np.float32)
    return transformed.reshape(h, w, components)


def prepare_cube(cube: np.ndarray, pca_components: int = 0, seed: int = 42) -> np.ndarray:
    normalized = normalize_cube_minmax(cube)
    return apply_pca(normalized, pca_components, seed)


def pad_cube(cube: np.ndarray, patch_size: int) -> np.ndarray:
    if patch_size <= 1:
        return cube
    if patch_size % 2 == 0:
        raise ValueError("patch_size must be odd")
    pad = patch_size // 2
    return np.pad(cube, ((pad, pad), (pad, pad), (0, 0)), mode="reflect")


def extract_patch(padded: np.ndarray, row: int, col: int, patch_size: int) -> np.ndarray:
    patch = padded[row : row + patch_size, col : col + patch_size, :]
    return np.transpose(patch, (2, 0, 1)).astype(np.float32)


def dihedral_augment(patch: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    # patch is [C, H, W]
    k = int(rng.integers(0, 4))
    if k:
        patch = np.rot90(patch, k=k, axes=(1, 2))
    if bool(rng.integers(0, 2)):
        patch = np.flip(patch, axis=2)
    return np.ascontiguousarray(patch)


class PatchDataset(Dataset):
    def __init__(
        self,
        cube: np.ndarray,
        coords: np.ndarray,
        labels: np.ndarray,
        *,
        patch_size: int = 13,
        input_type: str = "patch2d",
        augment: bool = False,
        seed: int = 42,
    ) -> None:
        self.cube = cube
        self.coords = np.asarray(coords, dtype=np.int64)
        self.labels = np.asarray(labels, dtype=np.int64)
        self.patch_size = int(patch_size)
        self.input_type = input_type
        self.augment = augment
        self.seed = int(seed)
        self.padded = pad_cube(cube, self.patch_size) if input_type != "spectra" else None

    def __len__(self) -> int:
        return int(len(self.labels))

    def __getitem__(self, index: int):
        row, col = int(self.coords[index, 0]), int(self.coords[index, 1])
        if self.input_type == "spectra":
            feature = self.cube[row, col].astype(np.float32)
        else:
            assert self.padded is not None
            patch = extract_patch(self.padded, row, col, self.patch_size)
            if self.augment:
                rng = np.random.default_rng(self.seed + index)
                patch = dihedral_augment(patch, rng)
            if self.input_type == "patch3d":
                feature = patch[np.newaxis, ...]
            else:
                feature = patch
        return torch.from_numpy(feature), int(self.labels[index])


class InferenceDataset(Dataset):
    def __init__(
        self,
        cube: np.ndarray,
        coords: np.ndarray,
        *,
        patch_size: int = 13,
        input_type: str = "patch2d",
    ) -> None:
        self.cube = cube
        self.coords = np.asarray(coords, dtype=np.int64)
        self.patch_size = int(patch_size)
        self.input_type = input_type
        self.padded = pad_cube(cube, self.patch_size) if input_type != "spectra" else None

    def __len__(self) -> int:
        return int(len(self.coords))

    def __getitem__(self, index: int):
        row, col = int(self.coords[index, 0]), int(self.coords[index, 1])
        if self.input_type == "spectra":
            feature = self.cube[row, col].astype(np.float32)
        else:
            assert self.padded is not None
            patch = extract_patch(self.padded, row, col, self.patch_size)
            feature = patch[np.newaxis, ...] if self.input_type == "patch3d" else patch
        return torch.from_numpy(feature), index


def make_loader(dataset: Dataset, batch_size: int, shuffle: bool, num_workers: int = 0) -> DataLoader:
    return DataLoader(
        dataset,
        batch_size=int(batch_size),
        shuffle=shuffle,
        num_workers=max(0, int(num_workers)),
        pin_memory=torch.cuda.is_available(),
        drop_last=False,
        persistent_workers=False,
    )


def spectra_features(cube: np.ndarray, coords: np.ndarray) -> np.ndarray:
    coords = np.asarray(coords, dtype=np.int64)
    return cube[coords[:, 0], coords[:, 1]].astype(np.float32)


def predict_full_scene(
    model: torch.nn.Module,
    cube: np.ndarray,
    *,
    gt: np.ndarray | None,
    patch_size: int,
    input_type: str,
    batch_size: int = 2048,
    device: torch.device | str = "cpu",
    labeled_only: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = cube.shape[:2]
    if labeled_only and gt is not None:
        positions = np.column_stack(np.where(gt > 0))
    else:
        rows, cols = np.meshgrid(np.arange(h), np.arange(w), indexing="ij")
        positions = np.column_stack([rows.ravel(), cols.ravel()])
    labels = np.zeros((h, w), dtype=np.int32)
    if len(positions) == 0:
        return labels, positions
    dataset = InferenceDataset(cube, positions, patch_size=patch_size, input_type=input_type)
    loader = DataLoader(dataset, batch_size=int(batch_size), shuffle=False, num_workers=0)
    model.eval()
    prediction_chunks: list[np.ndarray] = []
    with torch.no_grad():
        for features, _ in loader:
            features = features.to(device, non_blocking=True)
            logits = model(features)
            prediction_chunks.append(logits.argmax(dim=1).cpu().numpy().astype(np.int32))
    predictions = np.concatenate(prediction_chunks) if prediction_chunks else np.array([], dtype=np.int32)
    labels[positions[:, 0], positions[:, 1]] = predictions + 1  # 1-based for display, 0=background
    return labels, positions
