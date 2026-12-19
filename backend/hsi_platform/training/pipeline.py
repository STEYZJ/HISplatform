from __future__ import annotations

import numpy as np
import torch
from sklearn.decomposition import PCA
from torch.utils.data import DataLoader, Dataset


PREPROCESSING_VERSION = 2


def _minmax_params(flat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    flat = np.asarray(flat, dtype=np.float64)
    with np.errstate(all="ignore"):
        mins = np.nanmin(flat, axis=0)
        maxs = np.nanmax(flat, axis=0)
    mins = np.where(np.isfinite(mins), mins, 0.0).astype(np.float32)
    maxs = np.where(np.isfinite(maxs), maxs, 0.0).astype(np.float32)
    return mins, maxs


def _apply_minmax_params(cube: np.ndarray, mins: np.ndarray, maxs: np.ndarray) -> np.ndarray:
    cube = np.asarray(cube, dtype=np.float32)
    mins = np.asarray(mins, dtype=np.float32).reshape(1, 1, -1)
    maxs = np.asarray(maxs, dtype=np.float32).reshape(1, 1, -1)
    if mins.shape[-1] != cube.shape[-1]:
        raise ValueError(
            f"Min-max transform expects {mins.shape[-1]} bands but cube has {cube.shape[-1]}"
        )
    span = maxs - mins
    span = np.where(span <= 1e-8, 1.0, span)
    out = (cube - mins) / span
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def normalize_cube_minmax(cube: np.ndarray) -> np.ndarray:
    """Legacy whole-cube min-max normalization (kept for legacy checkpoints)."""
    cube = np.asarray(cube, dtype=np.float32)
    flat = cube.reshape(-1, cube.shape[-1])
    mins, maxs = _minmax_params(flat)
    return _apply_minmax_params(cube, mins, maxs)


def apply_pca(cube: np.ndarray, components: int, seed: int = 42) -> np.ndarray:
    """Legacy whole-cube PCA (kept for legacy checkpoints without a transform)."""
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


def _to_float_list(values: np.ndarray) -> list:
    array = np.asarray(values)
    return array.tolist()


def fit_preprocessing(
    cube: np.ndarray,
    coords: np.ndarray,
    pca_components: int = 0,
    seed: int = 42,
) -> dict:
    """Fit min-max and PCA transforms on the provided labeled train pixels only.

    The returned transform is JSON/torch-safe (nested builtin lists) so it can
    be embedded in checkpoints without pickling numpy objects.
    """
    cube = np.asarray(cube, dtype=np.float32)
    if cube.ndim != 3:
        raise ValueError(f"Expected 3-D cube, got shape {cube.shape}")
    rows = np.asarray(coords, dtype=np.int64)
    if rows.ndim != 2 or rows.shape[1] != 2:
        raise ValueError("Preprocessing coordinates must have shape (N, 2)")
    if rows.shape[0] == 0:
        raise ValueError("Cannot fit preprocessing transform without training pixels")
    h, w, bands = cube.shape
    if rows[:, 0].min() < 0 or rows[:, 0].max() >= h or rows[:, 1].min() < 0 or rows[:, 1].max() >= w:
        raise ValueError("Preprocessing coordinates are outside cube spatial bounds")
    samples = cube[rows[:, 0], rows[:, 1]]
    mins, maxs = _minmax_params(samples.reshape(-1, bands))
    normalized = _apply_minmax_params(
        samples.reshape(1, -1, bands), mins, maxs
    ).reshape(-1, bands)
    requested = int(pca_components or 0)
    pca_transform = None
    components_out = bands
    if requested > 0:
        effective = min(requested, bands, int(normalized.shape[0]))
        if effective <= 0:
            raise ValueError("PCA 组件数必须大于 0")
        pca = PCA(n_components=effective, whiten=True, random_state=seed)
        pca.fit(normalized)
        scale = np.sqrt(np.maximum(pca.explained_variance_, 1e-12)).astype(np.float32)
        pca_transform = {
            "n_components": int(effective),
            "whiten": True,
            "mean": _to_float_list(pca.mean_.astype(np.float64)),
            "components": _to_float_list(pca.components_.astype(np.float64)),
            "scale": _to_float_list(scale.astype(np.float64)),
        }
        components_out = int(effective)
    return {
        "version": PREPROCESSING_VERSION,
        "fit_on": "train_split_labeled_pixels",
        "bands_in": int(bands),
        "bands_out": int(components_out),
        "minmax": {
            "mins": _to_float_list(mins),
            "maxs": _to_float_list(maxs),
        },
        "pca": pca_transform,
        "pca_requested": requested,
    }


def transform_metadata(transform: dict | None) -> dict:
    """Return a compact descriptor for config/environment artifacts."""
    if not isinstance(transform, dict):
        return {}
    pca = transform.get("pca") if isinstance(transform.get("pca"), dict) else None
    return {
        "version": int(transform.get("version", 1)),
        "fit_on": str(transform.get("fit_on", "unknown")),
        "bands_in": int(transform.get("bands_in", 0)),
        "bands_out": int(transform.get("bands_out", transform.get("bands_in", 0))),
        "pca_components": int(pca.get("n_components", 0)) if pca else 0,
        "pca_whiten": bool(pca.get("whiten", True)) if pca else False,
    }


def _parse_transform(transform: dict) -> tuple[np.ndarray, np.ndarray, dict | None]:
    if not isinstance(transform, dict):
        raise ValueError("Invalid preprocessing transform")
    minmax = transform.get("minmax") if isinstance(transform.get("minmax"), dict) else None
    if minmax is None or "mins" not in minmax or "maxs" not in minmax:
        raise ValueError("Preprocessing transform is missing min-max parameters")
    mins = np.asarray(minmax["mins"], dtype=np.float32)
    maxs = np.asarray(minmax["maxs"], dtype=np.float32)
    if mins.ndim != 1 or maxs.shape != mins.shape:
        raise ValueError("Preprocessing min/max parameters have invalid shape")
    pca_raw = transform.get("pca")
    pca = None
    if pca_raw is not None:
        if not isinstance(pca_raw, dict):
            raise ValueError("Preprocessing PCA parameters are invalid")
        mean = np.asarray(pca_raw.get("mean"), dtype=np.float32)
        components = np.asarray(pca_raw.get("components"), dtype=np.float32)
        scale = np.asarray(pca_raw.get("scale"), dtype=np.float32)
        if mean.ndim != 1 or components.ndim != 2 or scale.ndim != 1:
            raise ValueError("Preprocessing PCA parameters have invalid shape")
        if components.shape[0] != scale.shape[0] or components.shape[1] != mean.shape[0]:
            raise ValueError("Preprocessing PCA parameter dimensions are inconsistent")
        pca = {
            "mean": mean,
            "components": components,
            "scale": scale,
            "whiten": bool(pca_raw.get("whiten", True)),
        }
    return mins, maxs, pca


def apply_preprocessing(cube: np.ndarray, transform: dict) -> np.ndarray:
    cube = np.asarray(cube, dtype=np.float32)
    if cube.ndim != 3:
        raise ValueError(f"Expected 3-D cube, got shape {cube.shape}")
    expected_in = transform.get("bands_in")
    if expected_in is not None and int(expected_in) != int(cube.shape[2]):
        raise ValueError(
            f"Preprocessing transform expects {int(expected_in)} input bands "
            f"but cube has {int(cube.shape[2])}"
        )
    mins, maxs, pca = _parse_transform(transform)
    if mins.shape[0] != cube.shape[2]:
        raise ValueError(
            f"Preprocessing transform expects {mins.shape[0]} input bands "
            f"but cube has {cube.shape[2]}"
        )
    normalized = _apply_minmax_params(cube, mins, maxs)
    expected_out = transform.get("bands_out")
    if pca is None:
        if expected_out is not None and int(expected_out) != int(normalized.shape[2]):
            raise ValueError(
                f"Preprocessing transform expects {int(expected_out)} output bands "
                f"but generated {normalized.shape[2]}"
            )
        return normalized
    h, w, bands = normalized.shape
    flat = normalized.reshape(-1, bands)
    projected = (flat - pca["mean"].reshape(1, -1)) @ pca["components"].T
    if pca["whiten"]:
        scale = np.where(np.abs(pca["scale"]) <= 1e-12, 1.0, pca["scale"])
        projected = projected / scale.reshape(1, -1)
    out = np.nan_to_num(projected, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
    if expected_out is not None and int(expected_out) != int(out.shape[1]):
        raise ValueError(
            f"Preprocessing transform expects {int(expected_out)} output bands "
            f"but generated {out.shape[1]}"
        )
    return out.reshape(h, w, out.shape[1])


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
