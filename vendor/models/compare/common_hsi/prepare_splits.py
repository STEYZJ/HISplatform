import argparse
import json
import os
import sys

import scipy.io as sio

if __package__ is None or __package__ == "":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common_hsi.data import DEFAULT_DATA_ROOT, DEFAULT_PATCH_SIZE, REQUESTED_DATASETS, load_dataset
from common_hsi.splits import DATASET_COMPARE_PROFILES, build_unified_split, save_split_npz, split_to_masks


def parse_datasets(value: str):
    if value.strip().lower() == "all":
        return list(REQUESTED_DATASETS)
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_args():
    parser = argparse.ArgumentParser(description="Prepare Mamba_test-compatible HSI splits for comparison models.")
    parser.add_argument("--datasets", default="all", help="Comma-separated datasets or all.")
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--output-root", default="/data2/lzj/lab/对比模型/common_hsi/splits")
    parser.add_argument(
        "--profile",
        choices=("first", "core"),
        default="core",
        help="first writes only the first Mamba_test core count; core writes every core count.",
    )
    parser.add_argument(
        "--train-count-per-class",
        type=int,
        default=None,
        help="Override profile and write one fixed per-class training count.",
    )
    parser.add_argument(
        "--split-mode",
        choices=("auto", "predefined", "stratified_fixed_count", "reference_protocol", "paper_protocol", "reference_based"),
        default="auto",
    )
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--patch-size", type=int, default=DEFAULT_PATCH_SIZE)
    parser.add_argument(
        "--no-train-as-val",
        action="store_true",
        help="Do not reuse train samples as validation when the main split has no explicit val set.",
    )
    parser.add_argument(
        "--write-mat-masks",
        action="store_true",
        help="Also write Train/Val/Test .mat masks beside the .npz file.",
    )
    return parser.parse_args()


def counts_for_dataset(dataset_name: str, args) -> list:
    if args.train_count_per_class is not None:
        return [int(args.train_count_per_class)]
    core = [int(v) for v in DATASET_COMPARE_PROFILES[dataset_name]["core"]]
    if args.profile == "first":
        return core[:1]
    return core


def main() -> None:
    args = parse_args()
    datasets = parse_datasets(args.datasets)
    os.makedirs(args.output_root, exist_ok=True)
    summaries = []
    for dataset_name in datasets:
        cube, gt = load_dataset(dataset_name, args.data_root)
        for train_count in counts_for_dataset(dataset_name, args):
            try:
                split = build_unified_split(
                    gt,
                    dataset_name,
                    data_root=args.data_root,
                    split_mode=args.split_mode,
                    train_count_per_class=train_count,
                    sample_size=train_count,
                    seed=args.seed,
                    val_ratio=args.val_ratio,
                    use_train_as_val=not args.no_train_as_val,
                )
            except ValueError as exc:
                summary = {
                    "dataset": dataset_name,
                    "train_count_per_class": train_count,
                    "patch_size": int(args.patch_size),
                    "skipped": True,
                    "reason": str(exc),
                }
                summaries.append(summary)
                print(json.dumps(summary, ensure_ascii=False))
                continue
            split_mode = split.metadata["split_mode"]
            basename = f"{dataset_name}_train{train_count}_{split_mode}_seed{args.seed}_patch{args.patch_size}"
            out_dir = os.path.join(args.output_root, dataset_name)
            npz_path = os.path.join(out_dir, f"{basename}.npz")
            save_split_npz(split, npz_path, gt_shape=gt.shape, patch_size=args.patch_size)
            if args.write_mat_masks:
                train_mask, val_mask, test_mask = split_to_masks(split, gt.shape, one_based_labels=True)
                sio.savemat(os.path.join(out_dir, f"{basename}_Train.mat"), {"Train": train_mask})
                sio.savemat(os.path.join(out_dir, f"{basename}_Val.mat"), {"Val": val_mask})
                sio.savemat(os.path.join(out_dir, f"{basename}_Test.mat"), {"Test": test_mask})
            summary = {
                "dataset": dataset_name,
                "train_count_per_class": train_count,
                "split_mode": split_mode,
                "patch_size": int(args.patch_size),
                "train": int(split.train_labels.shape[0]),
                "val": int(split.val_labels.shape[0]),
                "test": int(split.test_labels.shape[0]),
                "path": npz_path,
            }
            summaries.append(summary)
            print(json.dumps(summary, ensure_ascii=False))
    with open(os.path.join(args.output_root, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summaries, handle, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
