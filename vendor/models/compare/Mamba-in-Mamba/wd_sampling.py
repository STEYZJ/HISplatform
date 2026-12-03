import os
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np
from scipy import io


@dataclass(frozen=True)
class PaperProtocol:
    train_counts: Tuple[int, ...]
    val_counts: Tuple[int, ...]
    test_counts: Tuple[int, ...]


PAPER_PROTOCOLS: Dict[str, PaperProtocol] = {
    "PaviaU": PaperProtocol(
        train_counts=(22, 21, 16, 21, 11, 21, 15, 20, 9),
        val_counts=(63, 181, 18, 29, 11, 46, 10, 34, 8),
        test_counts=(6241, 17965, 1797, 2883, 1102, 4526, 971, 3330, 787),
    ),
    "WHU-Hi-LongKou": PaperProtocol(
        train_counts=(20, 20, 20, 20, 20, 20, 20, 20, 20),
        val_counts=(172, 41, 15, 315, 20, 59, 335, 35, 36),
        test_counts=(34239, 8233, 2916, 62797, 4031, 11695, 66621, 6989, 5103),
    ),
    "WHU-Hi-HongHu": PaperProtocol(
        train_counts=(20,) * 22,
        val_counts=(70, 17, 109, 816, 31, 222, 120, 20, 54, 61, 54, 44, 112, 36, 4, 36, 14, 16, 43, 17, 6, 20),
        test_counts=(13871, 3395, 21612, 162369, 6087, 44235, 23883, 3934, 10665, 12233, 10861, 8810, 22295, 7220, 898, 7126, 2896, 3101, 8569, 3369, 1222, 3920),
    ),
    "Houston": PaperProtocol(
        train_counts=(20, 19, 19, 19, 19, 18, 20, 19, 19, 19, 18, 19, 18, 18, 19),
        val_counts=(53, 53, 25, 53, 53, 7, 53, 52, 53, 52, 53, 52, 14, 12, 24),
        test_counts=(1000, 1011, 480, 1003, 1003, 136, 1019, 1001, 1006, 984, 1001, 989, 271, 235, 449),
    ),
}


SUPPORTED_WD_DATASETS = tuple(PAPER_PROTOCOLS.keys())

DEFAULT_WD_DATA_ROOT = os.environ.get("WDSSMAMBA_DATA_ROOT", "/data2/lzj/lab/Mamba_test/dataset")
DEFAULT_HOUSTON_SPLIT_ROOT = os.environ.get(
    "WDSSMAMBA_HOUSTON_SPLIT_ROOT",
    "/data2/lzj/lab/对比模型/WD-SSMamba/official_splits",
)

_ALIASES = {
    "pu": "PaviaU",
    "paviau": "PaviaU",
    "pavia": "PaviaU",
    "whuhilongkou": "WHU-Hi-LongKou",
    "whulk": "WHU-Hi-LongKou",
    "whuhihonghu": "WHU-Hi-HongHu",
    "honghu": "WHU-Hi-HongHu",
    "houston": "Houston",
    "houston2013": "Houston",
    "hous": "Houston",
}

_WHU_SPLIT_DIRS = {
    "WHU-Hi-LongKou": ("WHU-Hi-LongKou", "Training samples and test samples"),
    "WHU-Hi-HongHu": ("WHU-Hi-HongHu", "Training samples and test samples"),
}


def _normalize_dataset_name(dataset_name: str) -> str:
    return "".join(ch.lower() for ch in dataset_name if ch.isalnum())


def resolve_wd_dataset_name(dataset_name: str) -> str:
    normalized = _normalize_dataset_name(dataset_name)
    if normalized in _ALIASES:
        return _ALIASES[normalized]
    for canonical in PAPER_PROTOCOLS:
        if _normalize_dataset_name(canonical) == normalized:
            return canonical
    supported = ", ".join(SUPPORTED_WD_DATASETS)
    raise ValueError(
        "WD-SSMamba sampling is only available for {}. Got {!r}.".format(
            supported,
            dataset_name,
        )
    )


def _candidate_paths(*paths: str) -> List[str]:
    unique_paths = []
    for path in paths:
        if path is None:
            continue
        normalized = os.path.abspath(path)
        if normalized not in unique_paths:
            unique_paths.append(normalized)
    return unique_paths


def _find_existing_path(candidates: Sequence[str], description: str) -> str:
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(
        "Could not find {}. Checked: {}".format(description, list(candidates))
    )


def _load_single_variable(file_path: str) -> np.ndarray:
    content = io.loadmat(file_path)
    keys = [key for key in content.keys() if not key.startswith("__")]
    if len(keys) != 1:
        raise KeyError(
            "Expected exactly one variable in {}, found {}.".format(
                file_path,
                keys,
            )
        )
    return np.asarray(content[keys[0]])


def _validate_mask_against_gt(mask: np.ndarray, gt: np.ndarray, split_name: str) -> None:
    coords = np.argwhere(mask > 0)
    if coords.size == 0:
        raise ValueError("{} split is empty.".format(split_name))
    actual = gt[coords[:, 0], coords[:, 1]]
    expected = mask[coords[:, 0], coords[:, 1]]
    if not np.array_equal(actual, expected):
        mismatch_count = int(np.count_nonzero(actual != expected))
        raise ValueError(
            "{} split has {} label mismatches against the provided ground truth.".format(
                split_name,
                mismatch_count,
            )
        )


def _build_mask(shape: Tuple[int, int], parts: Sequence[Tuple[np.ndarray, int]]) -> np.ndarray:
    mask = np.zeros(shape, dtype=np.int64)
    for coords, class_id in parts:
        if coords.size > 0:
            mask[coords[:, 0], coords[:, 1]] = class_id
    return mask


def _build_random_count_split(gt: np.ndarray, protocol: PaperProtocol, seed: int) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    train_parts = []
    val_parts = []
    test_parts = []
    rng = np.random.default_rng(seed)

    for class_id, (train_count, val_count, test_count) in enumerate(
        zip(protocol.train_counts, protocol.val_counts, protocol.test_counts),
        start=1,
    ):
        coords = np.argwhere(gt == class_id)
        rng.shuffle(coords)
        required = train_count + val_count + test_count
        if coords.shape[0] < required:
            raise ValueError(
                "Class {} has only {} labeled pixels, but WD-SSMamba requires {}.".format(
                    class_id,
                    coords.shape[0],
                    required,
                )
            )
        train_parts.append((coords[:train_count], class_id))
        val_parts.append((coords[train_count:train_count + val_count], class_id))
        test_parts.append((coords[train_count + val_count:required], class_id))

    return (
        _build_mask(gt.shape, train_parts),
        _build_mask(gt.shape, val_parts),
        _build_mask(gt.shape, test_parts),
    )


def _load_whu_source_masks(dataset_name: str, data_root: str) -> Tuple[np.ndarray, np.ndarray]:
    folder_name, split_dir = _WHU_SPLIT_DIRS[dataset_name]
    roots = _candidate_paths(data_root, DEFAULT_WD_DATA_ROOT)
    train_candidates = []
    test_candidates = []
    for root in roots:
        train_candidates.extend(
            [
                os.path.join(root, folder_name, split_dir, "Train100.mat"),
                os.path.join(root, split_dir, "Train100.mat"),
                os.path.join(root, "Train100.mat"),
            ]
        )
        test_candidates.extend(
            [
                os.path.join(root, folder_name, split_dir, "Test100.mat"),
                os.path.join(root, split_dir, "Test100.mat"),
                os.path.join(root, "Test100.mat"),
            ]
        )

    train_path = _find_existing_path(train_candidates, "{} Train100.mat".format(dataset_name))
    test_path = _find_existing_path(test_candidates, "{} Test100.mat".format(dataset_name))
    return _load_single_variable(train_path), _load_single_variable(test_path)


def _build_whu_split(gt: np.ndarray, dataset_name: str, protocol: PaperProtocol, seed: int, data_root: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    train_source, test_source = _load_whu_source_masks(dataset_name, data_root)
    if train_source.shape != gt.shape or test_source.shape != gt.shape:
        raise ValueError(
            "{} official split masks do not match GT shape {}.".format(
                dataset_name,
                gt.shape,
            )
        )

    _validate_mask_against_gt(train_source, gt, "{} Train100".format(dataset_name))
    _validate_mask_against_gt(test_source, gt, "{} Test100".format(dataset_name))

    rng = np.random.default_rng(seed)
    train_parts = []
    val_parts = []
    test_parts = []

    for class_id, (train_count, val_count, test_count) in enumerate(
        zip(protocol.train_counts, protocol.val_counts, protocol.test_counts),
        start=1,
    ):
        train_candidates = np.argwhere(train_source == class_id)
        test_candidates = np.argwhere(test_source == class_id)
        rng.shuffle(train_candidates)
        rng.shuffle(test_candidates)

        if train_candidates.shape[0] < train_count:
            raise ValueError(
                "{} class {} has only {} source train pixels, but {} are required.".format(
                    dataset_name,
                    class_id,
                    train_candidates.shape[0],
                    train_count,
                )
            )
        if test_candidates.shape[0] < val_count:
            raise ValueError(
                "{} class {} has only {} source test pixels, but {} validation pixels are required.".format(
                    dataset_name,
                    class_id,
                    test_candidates.shape[0],
                    val_count,
                )
            )

        available_test_count = test_candidates.shape[0] - val_count
        effective_test_count = test_count
        if available_test_count < test_count:
            shortage = test_count - available_test_count
            if dataset_name == "WHU-Hi-LongKou" and class_id == 9 and shortage == 10:
                effective_test_count = available_test_count
            else:
                raise ValueError(
                    "{} class {} source test split has {} pixels, but val {} + test {} are required.".format(
                        dataset_name,
                        class_id,
                        test_candidates.shape[0],
                        val_count,
                        test_count,
                    )
                )

        train_parts.append((train_candidates[:train_count], class_id))
        val_parts.append((test_candidates[:val_count], class_id))
        test_parts.append(
            (
                test_candidates[val_count:val_count + effective_test_count],
                class_id,
            )
        )

    return (
        _build_mask(gt.shape, train_parts),
        _build_mask(gt.shape, val_parts),
        _build_mask(gt.shape, test_parts),
    )


def _append_roi_block(
    coords_parts: List[np.ndarray],
    label_parts: List[np.ndarray],
    coords_buffer: List[Tuple[int, int]],
    class_id: int,
) -> None:
    coords = np.asarray(coords_buffer, dtype=np.int64)
    coords_parts.append(coords)
    label_parts.append(np.full(coords.shape[0], class_id, dtype=np.int64))


def _load_houston_roi_txt(file_path: str, shape: Tuple[int, int]) -> Tuple[np.ndarray, np.ndarray]:
    coords_parts = []
    label_parts = []
    coords_buffer = []
    class_id = 1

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
                _append_roi_block(coords_parts, label_parts, coords_buffer, class_id)
                class_id += 1
                coords_buffer = []

            row = y_coord - 1
            col = x_coord - 1
            if not (0 <= row < shape[0] and 0 <= col < shape[1]):
                raise ValueError(
                    "Houston ROI coordinate ({}, {}) falls outside shape {}.".format(
                        x_coord,
                        y_coord,
                        shape,
                    )
                )
            coords_buffer.append((row, col))

    if coords_buffer:
        _append_roi_block(coords_parts, label_parts, coords_buffer, class_id)

    return np.concatenate(coords_parts, axis=0), np.concatenate(label_parts, axis=0)


def _load_houston_source_splits(gt: np.ndarray, data_root: str, split_root: str = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    roots = _candidate_paths(
        split_root,
        os.path.join(data_root, "Houston", "official_splits"),
        os.path.join(data_root, "official_splits"),
        DEFAULT_HOUSTON_SPLIT_ROOT,
        os.path.join(DEFAULT_WD_DATA_ROOT, "Houston", "official_splits"),
    )
    train_candidates = []
    test_candidates = []
    for root in roots:
        train_candidates.extend(
            [
                os.path.join(root, "Houston", "2013_IEEE_GRSS_DF_Contest_Samples_TR.txt"),
                os.path.join(root, "2013_IEEE_GRSS_DF_Contest_Samples_TR.txt"),
            ]
        )
        test_candidates.extend(
            [
                os.path.join(root, "Houston", "2013_IEEE_GRSS_DF_Contest_Samples_VA.txt"),
                os.path.join(root, "2013_IEEE_GRSS_DF_Contest_Samples_VA.txt"),
            ]
        )

    train_path = _find_existing_path(train_candidates, "Houston official train split")
    test_path = _find_existing_path(test_candidates, "Houston official validation/test split")

    train_coords, train_labels = _load_houston_roi_txt(train_path, gt.shape)
    test_coords, test_labels = _load_houston_roi_txt(test_path, gt.shape)

    if not np.array_equal(gt[train_coords[:, 0], train_coords[:, 1]], train_labels):
        raise ValueError("Houston official train split does not match the provided ground truth labels.")
    if not np.array_equal(gt[test_coords[:, 0], test_coords[:, 1]], test_labels):
        raise ValueError("Houston official test split does not match the provided ground truth labels.")

    return train_coords, train_labels, test_coords, test_labels


def _build_houston_split(gt: np.ndarray, protocol: PaperProtocol, seed: int, data_root: str, split_root: str = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    train_coords_all, train_labels_all, test_coords_all, test_labels_all = _load_houston_source_splits(
        gt,
        data_root,
        split_root,
    )
    rng = np.random.default_rng(seed)
    train_parts = []
    val_parts = []
    test_parts = []

    for class_id, (train_count, val_count, test_count) in enumerate(
        zip(protocol.train_counts, protocol.val_counts, protocol.test_counts),
        start=1,
    ):
        train_candidates = train_coords_all[train_labels_all == class_id].copy()
        test_candidates = test_coords_all[test_labels_all == class_id].copy()
        rng.shuffle(train_candidates)
        rng.shuffle(test_candidates)

        if train_candidates.shape[0] < train_count:
            raise ValueError(
                "Houston class {} source train split has only {} pixels, but {} are required.".format(
                    class_id,
                    train_candidates.shape[0],
                    train_count,
                )
            )

        required_test = val_count + test_count
        if test_candidates.shape[0] != required_test:
            raise ValueError(
                "Houston class {} source test split has {} pixels, but val {} + test {} are required.".format(
                    class_id,
                    test_candidates.shape[0],
                    val_count,
                    test_count,
                )
            )

        train_parts.append((train_candidates[:train_count], class_id))
        val_parts.append((test_candidates[:val_count], class_id))
        test_parts.append((test_candidates[val_count:required_test], class_id))

    return (
        _build_mask(gt.shape, train_parts),
        _build_mask(gt.shape, val_parts),
        _build_mask(gt.shape, test_parts),
    )


def build_wdssmamba_masks(
    gt: np.ndarray,
    dataset_name: str,
    seed: int = 0,
    data_root: str = None,
    houston_split_root: str = None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    if gt.ndim != 2:
        raise ValueError("Expected a 2D ground-truth array, got shape {}.".format(gt.shape))
    if np.any(gt < 0):
        raise ValueError(
            "build_wdssmamba_masks expects GT with 0 for unlabeled pixels and positive class ids."
        )

    canonical_name = resolve_wd_dataset_name(dataset_name)
    protocol = PAPER_PROTOCOLS[canonical_name]
    data_root = data_root or DEFAULT_WD_DATA_ROOT

    if canonical_name in _WHU_SPLIT_DIRS:
        return _build_whu_split(gt, canonical_name, protocol, seed, data_root)
    if canonical_name == "Houston":
        return _build_houston_split(gt, protocol, seed, data_root, houston_split_root)
    return _build_random_count_split(gt, protocol, seed)
