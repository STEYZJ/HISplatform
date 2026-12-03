"""Data protocol for the CSPT2 reproduction.

The data split follows the Mamba_test main model exactly ("数据划分跟着
Mamba_test 走"):

* ``split_mode = reference_protocol``: the per-class train/val/test quota
  table is the one used by the Mamba_test mainline
  (``artical/写的论文/step4_full_pipeline.py: REFERENCE_PROTOCOL_SPLITS``).
  It is also the table shared by ``对比模型/common_hsi`` (``REFERENCE_PROTOCOLS``);
  the two are character-for-character identical, and a unit test checks that
  this module reproduces ``common_hsi``'s split arrays for the same seed.
* ``split_seed_mode = random``: every repetition draws a fresh split seed
  from ``np.random.SeedSequence()``; the entropy is recorded in the run
  summary so the split can be replayed exactly.
* model initialisation uses a fixed seed (49 by default), like the mainline
  ``DEFAULT_SEED``.
* PaviaU reference protocol has no validation pixels (``val = 0``); no
  train-as-val fallback is performed (the run then uses the final epoch,
  matching the mainline ``training_protocol='final'`` convention).

Preprocessing mirrors the shared Mamba_test patch pipeline:
per-band min-max normalisation over the whole cube (``common_hsi.normalize_cube``),
reflect padding for patch extraction, channel-first patches
``C x patch x patch``, dihedral-8 augmentation of training patches.

This module is self-contained (no import of ``common_hsi`` at runtime); the
``common_hsi`` equivalence check lives in ``tests/test_data.py`` only.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.io as sio
import torch
from torch.utils.data import DataLoader, Dataset

# ---------------------------------------------------------------------------
# Datasets (paths verified against /data2/lzj/lab/Mamba_test/dataset)
# ---------------------------------------------------------------------------
DATASET_CONFIGS: Dict[str, Dict[str, object]] = {
    "Botswana": {
        "image": "Botswana/Botswana.mat",
        "image_key": "Botswana",
        "label": "Botswana/Botswana_gt.mat",
        "label_key": "Botswana_gt",
        "num_classes": 14,
        "class_names": (
            "Water", "Hippo grass", "Floodplain grasses 1", "Floodplain grass 2",
            "Reeds", "Riparian", "Firescar", "Island interior",
            "Acacia woodlands", "Acacia shrublands", "Acacia grasslands",
            "Short mopane", "Mixed mopane", "Exposed soils",
        ),
    },
    "PaviaU": {
        "image": "PaviaU/PaviaU.mat",
        "image_key": "paviaU",
        "label": "PaviaU/PaviaU_gt.mat",
        "label_key": "paviaU_gt",
        "num_classes": 9,
        "class_names": (
            "Asphalt", "Meadows", "Gravel", "Trees", "Painted metal sheets",
            "Bare soil", "Bitumen", "Self-blocking bricks", "Shadows",
        ),
    },
    "KSC": {
        "image": "KSC/KSC.mat",
        "image_key": "KSC",
        "label": "KSC/KSC_gt.mat",
        "label_key": "KSC_gt",
        "num_classes": 13,
        "class_names": (
            "Scrub", "Willow swamp", "CP hammock", "Slash pine",
            "Oak/Broadleaf", "Hardwood", "Swamp", "Graminoid marsh",
            "Spartina marsh", "Cattail marsh", "Salt marsh", "Mud flats",
            "Water",
        ),
    },
    "WHU-Hi-LongKou": {
        "image": "WHU-Hi-LongKou/WHU_Hi_LongKou.mat",
        "image_key": "WHU_Hi_LongKou",
        "label": "WHU-Hi-LongKou/WHU_Hi_LongKou_gt.mat",
        "label_key": "WHU_Hi_LongKou_gt",
        "num_classes": 9,
        "class_names": (
            "Corn", "Cotton", "Sesame", "Broad-leaf soybean",
            "Narrow-leaf soybean", "Rice", "Water", "Roads and houses",
            "Mixed weed",
        ),
    },
}

DATASET_ALIASES = {
    "botswana": "Botswana",
    "ksc": "KSC",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "paviauniversity": "PaviaU",
    "longkou": "WHU-Hi-LongKou",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "whuhilongkou": "WHU-Hi-LongKou",
    "whu_hi_longkou": "WHU-Hi-LongKou",
}

DEFAULT_DATA_ROOT = "/data2/lzj/lab/Mamba_test/dataset"
DEFAULT_PATCH_SIZE = 13

# ---------------------------------------------------------------------------
# Mamba_test mainline reference protocol (split_mode='reference_protocol').
# Source: Mamba_test/artical/写的论文/step4_full_pipeline.py
#         REFERENCE_PROTOCOL_SPLITS (identical to 对比模型/common_hsi
#         REFERENCE_PROTOCOLS).  Values are per-class counts, class 1..K.
# ---------------------------------------------------------------------------
REFERENCE_PROTOCOLS: Dict[str, Dict[str, object]] = {
    "Botswana": {
        "reference": "CP-Transformer / CSPT",
        "train_counts": (20,) * 14,
        "val_counts": (14, 5, 13, 11, 13, 13, 13, 10, 16, 12, 15, 9, 13, 5),
        "test_counts": (236, 76, 218, 184, 236, 236, 226, 173, 278, 216, 270, 152, 235, 70),
    },
    "KSC": {
        "reference": "CP-Transformer / CSPT",
        "train_counts": (20,) * 13,
        "val_counts": (38, 12, 13, 13, 8, 11, 5, 22, 26, 20, 21, 25, 46),
        "test_counts": (703, 211, 223, 219, 133, 198, 80, 389, 474, 364, 378, 458, 861),
    },
    "PaviaU": {
        "reference": "SS-Mamba",
        "train_counts": (20,) * 9,
        "val_counts": (0,) * 9,
        "test_counts": (6611, 18629, 2079, 3044, 1325, 5009, 1310, 3662, 927),
    },
    "WHU-Hi-LongKou": {
        "reference": "WD-SSMamba",
        "train_counts": (20,) * 9,
        "val_counts": (172, 41, 15, 315, 20, 59, 335, 35, 36),
        "test_counts": (34239, 8233, 2916, 62797, 4031, 11695, 66621, 6989, 5103),
    },
}


def normalize_dataset_name(dataset_name: str) -> str:
    key = str(dataset_name).strip()
    normalized = DATASET_ALIASES.get(key.lower().replace(" ", ""), key)
    if normalized not in DATASET_CONFIGS:
        raise ValueError(
            f"Unsupported dataset: {dataset_name}. Choices: {sorted(DATASET_CONFIGS)}"
        )
    return normalized


def dataset_num_classes(dataset_name: str) -> int:
    return int(DATASET_CONFIGS[normalize_dataset_name(dataset_name)]["num_classes"])


def validate_class_labels(gt: np.ndarray, dataset_name: str) -> int:
    """Return K after checking the GT labels are contiguous 1..K (0 = background)."""
    dataset_name = normalize_dataset_name(dataset_name)
    labels = np.unique(gt)
    foreground = [int(v) for v in labels if int(v) > 0]
    expected = list(range(1, len(foreground) + 1))
    if foreground != expected:
        raise ValueError(
            f"{dataset_name}: ground-truth labels must be contiguous 1..K, got {foreground}"
        )
    configured = dataset_num_classes(dataset_name)
    if len(foreground) != configured:
        raise ValueError(
            f"{dataset_name}: expected {configured} classes, found {len(foreground)}"
        )
    return len(foreground)


def load_dataset(
    dataset_name: str, data_root: str = DEFAULT_DATA_ROOT
) -> Tuple[np.ndarray, np.ndarray]:
    """Load (cube, gt) as float32 / int64 arrays."""
    dataset_name = normalize_dataset_name(dataset_name)
    config = DATASET_CONFIGS[dataset_name]
    image_path = os.path.join(data_root, str(config["image"]))
    label_path = os.path.join(data_root, str(config["label"]))
    if not os.path.isfile(image_path):
        raise FileNotFoundError(f"missing image file: {image_path}")
    if not os.path.isfile(label_path):
        raise FileNotFoundError(f"missing label file: {label_path}")

    image_data = sio.loadmat(image_path)
    label_data = sio.loadmat(label_path)
    image_key = str(config["image_key"])
    label_key = str(config["label_key"])
    if image_key not in image_data:
        raise KeyError(f"{image_key} not found in {image_path}")
    if label_key not in label_data:
        raise KeyError(f"{label_key} not found in {label_path}")

    cube = np.asarray(image_data[image_key], dtype=np.float32)
    gt = np.asarray(label_data[label_key], dtype=np.int64)
    if cube.ndim != 3 or gt.ndim != 2:
        raise ValueError(f"expected H x W x B cube and H x W gt, got {cube.shape} / {gt.shape}")
    if cube.shape[:2] != gt.shape:
        raise ValueError(f"cube/gt spatial mismatch: {cube.shape[:2]} vs {gt.shape}")
    return cube, gt


def normalize_cube_minmax(cube: np.ndarray) -> np.ndarray:
    """Per-band min-max normalisation to [0, 1] (Mamba_test patch pipeline)."""
    cube = np.asarray(cube, dtype=np.float32)
    band_min = cube.min(axis=(0, 1), keepdims=True)
    band_max = cube.max(axis=(0, 1), keepdims=True)
    return ((cube - band_min) / np.maximum(band_max - band_min, 1e-6)).astype(np.float32)


# ---------------------------------------------------------------------------
# Split construction (Mamba_test reference_protocol semantics)
# ---------------------------------------------------------------------------
@dataclass
class SplitData:
    dataset: str
    split_seed: int
    split_seed_mode: str
    train_coords: np.ndarray
    train_labels: np.ndarray
    val_coords: np.ndarray
    val_labels: np.ndarray
    test_coords: np.ndarray
    test_labels: np.ndarray
    class_stats: List[Dict[str, int]] = field(default_factory=list)

    @property
    def val_count(self) -> int:
        return int(self.val_labels.shape[0])

    @property
    def train_count(self) -> int:
        return int(self.train_labels.shape[0])

    @property
    def test_count(self) -> int:
        return int(self.test_labels.shape[0])


def draw_split_seed() -> int:
    """Draw a fresh split seed like the mainline's ``split_seed_mode='random'``.

    The mainline does ``seed_sequence = np.random.SeedSequence();
    entropy = int(seed_sequence.entropy)`` and records the entropy.  The
    entropy is an integer that can be fed back to ``np.random.default_rng``
    to reproduce the exact same split.
    """
    seed_sequence = np.random.SeedSequence()
    return int(seed_sequence.entropy)


def _split_rng(split_seed: Optional[int]) -> Tuple[np.random.Generator, int, str]:
    if split_seed is None:
        seed_sequence = np.random.SeedSequence()
        seed = int(seed_sequence.entropy)
        return np.random.default_rng(seed_sequence), seed, "random"
    seed = int(split_seed)
    return np.random.default_rng(seed), seed, "fixed"


def build_reference_protocol_split(
    gt: np.ndarray,
    dataset_name: str,
    split_seed: Optional[int] = None,
) -> SplitData:
    """Build the train/val/test split with the Mamba_test reference protocol.

    Per-class three-way cut: one permutation per class, then
    ``[train | val | test]`` slices (identical to the mainline
    ``_build_reference_protocol_split``).  Pixels beyond the quota are unused.

    Args:
        gt: H x W ground truth with labels 1..K and 0 as background.
        dataset_name: one of Botswana / PaviaU / KSC / WHU-Hi-LongKou.
        split_seed: ``None`` draws a fresh random seed (mainline default);
            an integer replays a recorded split exactly.
    """
    dataset_name = normalize_dataset_name(dataset_name)
    protocol = REFERENCE_PROTOCOLS[dataset_name]
    num_classes = validate_class_labels(gt, dataset_name)

    train_counts = tuple(int(v) for v in protocol["train_counts"])
    val_counts = tuple(int(v) for v in protocol["val_counts"])
    test_counts = tuple(int(v) for v in protocol["test_counts"])
    if not (len(train_counts) == len(val_counts) == len(test_counts) == num_classes):
        raise ValueError(
            f"{dataset_name}: reference protocol class mismatch "
            f"({len(train_counts)}/{len(val_counts)}/{len(test_counts)} vs {num_classes})"
        )

    rng, split_seed, split_seed_mode = _split_rng(split_seed)

    class_ids = sorted(int(v) for v in np.unique(gt) if int(v) > 0)
    tr_c: List[np.ndarray] = []
    tr_y: List[np.ndarray] = []
    va_c: List[np.ndarray] = []
    va_y: List[np.ndarray] = []
    te_c: List[np.ndarray] = []
    te_y: List[np.ndarray] = []
    class_stats: List[Dict[str, int]] = []

    for index, class_id in enumerate(class_ids):
        positions = np.column_stack(np.where(gt == class_id))  # row-major order
        total = int(positions.shape[0])
        train_count = train_counts[index]
        val_count = val_counts[index]
        test_count = test_counts[index]
        required = train_count + val_count + test_count
        if total < required:
            raise ValueError(
                f"{dataset_name} class {class_id}: {total} labeled pixels < "
                f"required {required} (train={train_count}, val={val_count}, test={test_count})"
            )

        shuffled = positions[rng.permutation(total)]
        train = shuffled[:train_count]
        val = shuffled[train_count:train_count + val_count]
        test = shuffled[train_count + val_count:train_count + val_count + test_count]
        unused = total - required
        label = class_id - 1

        tr_c.append(train.astype(np.int32, copy=False))
        tr_y.append(np.full(train.shape[0], label, dtype=np.int64))
        if val.size:
            va_c.append(val.astype(np.int32, copy=False))
            va_y.append(np.full(val.shape[0], label, dtype=np.int64))
        if test.size:
            te_c.append(test.astype(np.int32, copy=False))
            te_y.append(np.full(test.shape[0], label, dtype=np.int64))

        class_stats.append(
            {
                "class_id": int(class_id),
                "total_count": total,
                "train_count": int(train.shape[0]),
                "val_count": int(val.shape[0]),
                "test_count": int(test.shape[0]),
                "unused_count": int(unused),
            }
        )

    def _cat(arrays: Sequence[np.ndarray], dtype) -> np.ndarray:
        if not arrays:
            return np.empty((0, 2), dtype=dtype) if dtype == np.int32 else np.empty((0,), dtype=dtype)
        return np.concatenate(arrays, axis=0)

    return SplitData(
        dataset=dataset_name,
        split_seed=int(split_seed),
        split_seed_mode=split_seed_mode,
        train_coords=_cat(tr_c, np.int32),
        train_labels=_cat(tr_y, np.int64),
        val_coords=_cat(va_c, np.int32),
        val_labels=_cat(va_y, np.int64),
        test_coords=_cat(te_c, np.int32),
        test_labels=_cat(te_y, np.int64),
        class_stats=class_stats,
    )


def split_fingerprint(split: SplitData) -> Dict[str, object]:
    """SHA-256 of coords+labels for each subset (replay/audit trail)."""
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


def save_split_npz(split: SplitData, path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    np.savez_compressed(
        path,
        dataset=np.asarray(split.dataset),
        # The random split seed is a 128-bit SeedSequence entropy value, which
        # does not fit into int64; store the decimal string so it can be
        # replayed exactly with --split-seed.
        split_seed=np.asarray(str(split.split_seed)),
        split_seed_mode=np.asarray(split.split_seed_mode),
        train_coords=split.train_coords,
        train_labels=split.train_labels,
        val_coords=split.val_coords,
        val_labels=split.val_labels,
        test_coords=split.test_coords,
        test_labels=split.test_labels,
    )


def split_to_masks(split: SplitData, shape: Tuple[int, int]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    masks = []
    for name in ("train", "val", "test"):
        coords = getattr(split, f"{name}_coords")
        mask = np.zeros(shape, dtype=bool)
        if coords.size:
            mask[coords[:, 0], coords[:, 1]] = True
        masks.append(mask)
    return tuple(masks)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Patch extraction / datasets
# ---------------------------------------------------------------------------
def _patch_padding(patch_size: int) -> Tuple[int, int]:
    if patch_size <= 0:
        raise ValueError("patch_size must be positive")
    if patch_size % 2 == 0:
        return patch_size // 2 - 1, patch_size // 2
    half = patch_size // 2
    return half, half


class PatchExtractor:
    """Extract channel-first patches with reflect padding at the borders."""

    def __init__(self, cube: np.ndarray, patch_size: int = DEFAULT_PATCH_SIZE) -> None:
        self.patch_size = int(patch_size)
        before, after = _patch_padding(self.patch_size)
        self.cube = np.pad(
            np.asarray(cube, dtype=np.float32),
            ((before, after), (before, after), (0, 0)),
            mode="reflect",
        )

    def extract(self, row: int, col: int) -> np.ndarray:
        patch = self.cube[row:row + self.patch_size, col:col + self.patch_size, :]
        return np.ascontiguousarray(np.transpose(patch, (2, 0, 1)), dtype=np.float32)

    def extract_batch(self, coords: np.ndarray) -> np.ndarray:
        """Vectorised extraction used by the evaluation loader."""
        ps = self.patch_size
        out = np.empty((coords.shape[0], self.cube.shape[2], ps, ps), dtype=np.float32)
        for index, (row, col) in enumerate(coords):
            out[index] = np.transpose(
                self.cube[row:row + ps, col:col + ps, :], (2, 0, 1)
            )
        return out


def _dihedral_transform(patch: np.ndarray, index: int) -> np.ndarray:
    """The 8 elements of the dihedral group acting on the spatial axes."""
    index = int(index) % 8
    transformed = patch
    if index >= 4:
        transformed = transformed[:, :, ::-1]
    transformed = np.rot90(transformed, k=index % 4, axes=(1, 2))
    return np.ascontiguousarray(transformed, dtype=np.float32)


class PatchDataset(Dataset):
    """Patch dataset; with ``augment=True`` every sample appears 8 times."""

    def __init__(
        self,
        extractor: PatchExtractor,
        coords: np.ndarray,
        labels: np.ndarray,
        augment: bool = False,
    ) -> None:
        self.extractor = extractor
        self.coords = np.asarray(coords, dtype=np.int64)
        self.labels = np.asarray(labels, dtype=np.int64)
        self.augment = bool(augment)
        self.factor = 8 if self.augment else 1

    def __len__(self) -> int:
        return int(self.labels.shape[0]) * self.factor

    def __getitem__(self, index: int):
        sample_index = index // self.factor
        if self.augment:
            aug_index = index % self.factor
        else:
            aug_index = 0
        row, col = self.coords[sample_index]
        patch = self.extractor.extract(int(row), int(col))
        if self.augment:
            patch = _dihedral_transform(patch, aug_index)
        return torch.from_numpy(patch), torch.tensor(int(self.labels[sample_index]), dtype=torch.long)


def make_loader(
    dataset: Dataset,
    batch_size: int,
    shuffle: bool,
    num_workers: int = 8,
    seed: int = 49,
    pin_memory: bool = True,
) -> DataLoader:
    generator = None
    if shuffle:
        generator = torch.Generator()
        generator.manual_seed(int(seed))
    return DataLoader(
        dataset,
        batch_size=int(batch_size),
        shuffle=bool(shuffle),
        generator=generator,
        num_workers=int(num_workers),
        pin_memory=bool(pin_memory) and torch.cuda.is_available(),
        drop_last=False,
        persistent_workers=int(num_workers) > 0,
    )


def class_names(dataset_name: str, num_classes: int) -> List[str]:
    names = DATASET_CONFIGS[normalize_dataset_name(dataset_name)].get("class_names")
    if names and len(names) >= num_classes:
        return list(names[:num_classes])
    return [f"class_{i + 1}" for i in range(num_classes)]
