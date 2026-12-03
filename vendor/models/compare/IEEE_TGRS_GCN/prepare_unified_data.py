import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import scipy.io as sio
import scipy.sparse as sp

COMPARISON_ROOT = Path(__file__).resolve().parents[1]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import (
    DEFAULT_DATA_ROOT,
    DEFAULT_PATCH_SIZE,
    REQUESTED_DATASETS,
    build_unified_split,
    extract_center_spectra,
    extract_patch_matrix,
    load_dataset,
    normalize_cube,
)


def _maybe_limit(coords, labels, limit, seed):
    if limit is None or limit <= 0 or labels.shape[0] <= limit:
        return coords, labels
    rng = np.random.default_rng(seed)
    indices = rng.choice(labels.shape[0], size=limit, replace=False)
    return coords[indices], labels[indices]


def _identity_graph(size, dense_limit):
    if size <= dense_limit:
        return np.eye(size, dtype=np.float32)
    return sp.eye(size, dtype=np.float32, format="csr")


def prepare(args):
    cube, gt = load_dataset(args.dataset, args.data_root)
    cube = normalize_cube(cube)
    split = build_unified_split(
        gt,
        args.dataset,
        data_root=args.data_root,
        split_mode=args.split_mode,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        seed=args.seed,
        val_ratio=args.val_ratio,
        use_train_as_val=not args.no_train_as_val,
    )
    train_coords, train_labels = _maybe_limit(split.train_coords, split.train_labels, args.max_train_samples, args.seed)
    test_coords, test_labels = _maybe_limit(split.test_coords, split.test_labels, args.max_test_samples, args.seed + 1)

    train_x = extract_center_spectra(cube, train_coords)
    test_x = extract_center_spectra(cube, test_coords)
    x_train = extract_patch_matrix(cube, train_coords, args.patch_size)
    x_test = extract_patch_matrix(cube, test_coords, args.patch_size)

    hsi_cnn_dir = Path(args.output_root) / "HSI_CNN"
    hsi_gcn_dir = Path(args.output_root) / "HSI_GCN"
    hsi_cnn_dir.mkdir(parents=True, exist_ok=True)
    hsi_gcn_dir.mkdir(parents=True, exist_ok=True)

    sio.savemat(hsi_cnn_dir / "X_train.mat", {"X_train": x_train})
    sio.savemat(hsi_cnn_dir / "Y_train.mat", {"Y_train": train_labels.reshape(-1, 1) + 1})
    sio.savemat(hsi_cnn_dir / "X_test.mat", {"X_test": x_test})
    sio.savemat(hsi_cnn_dir / "Y_test.mat", {"Y_test": test_labels.reshape(-1, 1) + 1})

    sio.savemat(hsi_gcn_dir / "Train_X.mat", {"Train_X": train_x})
    sio.savemat(hsi_gcn_dir / "TrLabel.mat", {"TrLabel": train_labels.reshape(-1, 1) + 1})
    sio.savemat(hsi_gcn_dir / "Test_X.mat", {"Test_X": test_x})
    sio.savemat(hsi_gcn_dir / "TeLabel.mat", {"TeLabel": test_labels.reshape(-1, 1) + 1})
    sio.savemat(hsi_gcn_dir / "Train_L.mat", {"Train_L": _identity_graph(train_x.shape[0], args.dense_graph_limit)})
    sio.savemat(hsi_gcn_dir / "Test_L.mat", {"Test_L": _identity_graph(test_x.shape[0], args.dense_graph_limit)})

    all_x = np.concatenate([train_x, test_x], axis=0)
    all_y = np.concatenate([train_labels, test_labels], axis=0).reshape(-1, 1) + 1
    sio.savemat(hsi_gcn_dir / "ALL_X.mat", {"ALL_X": all_x})
    sio.savemat(hsi_gcn_dir / "ALL_Y.mat", {"ALL_Y": all_y})
    sio.savemat(hsi_gcn_dir / "ALL_L.mat", {"ALL_L": _identity_graph(all_x.shape[0], args.dense_graph_limit)})
    np.save(Path(args.output_root) / "train_coords.npy", train_coords)
    np.save(Path(args.output_root) / "test_coords.npy", test_coords)

    metadata = {
        "dataset": args.dataset,
        "data_root": args.data_root,
        "gt_shape": [int(gt.shape[0]), int(gt.shape[1])],
        "split_mode": split.metadata.get("split_mode"),
        "requested_split_mode": args.split_mode,
        "seed": args.seed,
        "patch_size": args.patch_size,
        "bands": int(cube.shape[-1]),
        "num_classes": int(gt.max()),
        "train_count": int(train_labels.shape[0]),
        "test_count": int(test_labels.shape[0]),
        "note": "Graph matrices are identity by default; use this as the unified split/data adapter for the legacy TensorFlow scripts.",
    }
    with open(Path(args.output_root) / "unified_metadata.json", "w", encoding="utf-8") as handle:
        json.dump(metadata, handle, indent=2, ensure_ascii=False)
    print(json.dumps(metadata, indent=2, ensure_ascii=False))


def build_parser():
    parser = argparse.ArgumentParser(description="Prepare unified .mat files for IEEE_TGRS_GCN legacy scripts.")
    parser.add_argument("--dataset", default="PaviaU", choices=REQUESTED_DATASETS)
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--split-mode", default="auto", choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"])
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--no-train-as-val", action="store_true")
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--patch-size", type=int, default=DEFAULT_PATCH_SIZE)
    parser.add_argument("--output-root", default=str(Path(__file__).resolve().parent))
    parser.add_argument("--max-train-samples", type=int, default=0)
    parser.add_argument("--max-test-samples", type=int, default=0)
    parser.add_argument("--dense-graph-limit", type=int, default=5000)
    return parser


if __name__ == "__main__":
    prepare(build_parser().parse_args())
