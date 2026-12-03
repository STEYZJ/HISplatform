import argparse
import json
import os
import random
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List

import numpy as np
import torch
from torch.utils.data import DataLoader

from .data import (
    DEFAULT_DATA_ROOT,
    DEFAULT_OFFICIAL_SPLIT_ROOT,
    PatchDataset,
    PatchExtractor,
    build_houston_official_split,
    build_houston_official_paper_split,
    build_paper_split,
    load_dataset,
    normalize_cube,
)
from .model import WDSSMamba, count_parameters
from .paper_protocol import PAPER_PROTOCOLS

COMPARISON_ROOT = Path(__file__).resolve().parents[2]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

import common_hsi

UNIFIED_SPLIT_MODES = {"auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"}


@dataclass
class RunMetrics:
    seed: int
    best_epoch: int
    oa: float
    aa: float
    kappa: float
    loss: float
    train_seconds: float
    eval_seconds: float


def set_seed(seed: int):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def confusion_matrix(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> np.ndarray:
    matrix = np.zeros((num_classes, num_classes), dtype=np.int64)
    for target, prediction in zip(targets, predictions):
        matrix[int(target), int(prediction)] += 1
    return matrix


def compute_metrics(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> Dict[str, float]:
    matrix = confusion_matrix(targets, predictions, num_classes)
    total = matrix.sum()
    correct = np.trace(matrix)
    oa = 100.0 * correct / max(total, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        per_class = np.divide(np.diag(matrix), matrix.sum(axis=1), where=matrix.sum(axis=1) > 0)
    per_class = np.nan_to_num(per_class, nan=0.0)
    aa = 100.0 * per_class.mean()
    row_marginals = matrix.sum(axis=1)
    col_marginals = matrix.sum(axis=0)
    pe = float((row_marginals * col_marginals).sum()) / float(max(total * total, 1))
    po = float(correct) / float(max(total, 1))
    denominator = max(1.0 - pe, 1e-12)
    kappa = 100.0 * (po - pe) / denominator
    return {
        "oa": float(oa),
        "aa": float(aa),
        "kappa": float(kappa),
        "confusion_matrix": matrix.tolist(),
        "per_class_accuracy": (per_class * 100.0).tolist(),
    }


def create_loaders(args, dataset_name: str, seed: int):
    if args.split in UNIFIED_SPLIT_MODES:
        cube, gt = common_hsi.load_dataset(dataset_name, args.data_root)
        cube = common_hsi.normalize_cube(cube)
        split = common_hsi.build_unified_split(
            gt,
            dataset_name,
            data_root=args.data_root,
            split_mode=args.split,
            train_count_per_class=args.train_count_per_class,
            sample_size=args.sample_size,
            seed=seed,
            val_ratio=args.val_ratio,
            use_train_as_val=not args.no_train_as_val,
        )
    else:
        cube, gt = load_dataset(dataset_name, args.data_root)
        cube = normalize_cube(cube)
    if args.split == "paper":
        split = build_paper_split(dataset_name, gt, seed, data_root=args.data_root)
    elif args.split == "official":
        if dataset_name != "Houston":
            raise ValueError("Official split mode is currently supported only for Houston.")
        if args.houston_official_paper_protocol:
            split = build_houston_official_paper_split(
                gt,
                seed=seed,
                data_root=args.data_root,
                split_root=args.official_split_root,
            )
        else:
            split = build_houston_official_split(
                gt,
                data_root=args.data_root,
                split_root=args.official_split_root,
            )
    elif args.split not in UNIFIED_SPLIT_MODES:
        raise ValueError(f"Unsupported split mode: {args.split}")
    extractor = common_hsi.PatchExtractor(cube, args.patch_size) if args.split in UNIFIED_SPLIT_MODES else PatchExtractor(cube, args.patch_size)

    dataset_cls = common_hsi.PatchDataset if args.split in UNIFIED_SPLIT_MODES else PatchDataset
    train_dataset = dataset_cls(extractor, split.train_coords, split.train_labels, augment=True)
    val_coords = split.val_coords if split.val_labels.size else split.train_coords
    val_labels = split.val_labels if split.val_labels.size else split.train_labels
    val_dataset = dataset_cls(extractor, val_coords, val_labels, augment=False)
    test_dataset = dataset_cls(extractor, split.test_coords, split.test_labels, augment=False)

    loader_kwargs = {
        "num_workers": args.num_workers,
        "pin_memory": args.device == "cuda",
    }

    train_loader = DataLoader(
        train_dataset,
        batch_size=args.batch_size,
        shuffle=True,
        drop_last=False,
        **loader_kwargs,
    )
    val_loader = DataLoader(
        val_dataset,
        batch_size=args.eval_batch_size,
        shuffle=False,
        drop_last=False,
        **loader_kwargs,
    )
    test_loader = DataLoader(
        test_dataset,
        batch_size=args.eval_batch_size,
        shuffle=False,
        drop_last=False,
        **loader_kwargs,
    )
    return cube.shape[-1], int(gt.max()), split, train_loader, val_loader, test_loader, gt, extractor, dataset_cls


def evaluate(model, loader, criterion, device, num_classes):
    model.eval()
    losses: List[float] = []
    predictions: List[np.ndarray] = []
    targets: List[np.ndarray] = []

    with torch.no_grad():
        for inputs, labels in loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            logits = model(inputs)
            loss = criterion(logits, labels)
            losses.append(float(loss.item()) * inputs.size(0))
            predictions.append(torch.argmax(logits, dim=1).cpu().numpy())
            targets.append(labels.cpu().numpy())

    predictions_np = np.concatenate(predictions, axis=0)
    targets_np = np.concatenate(targets, axis=0)
    metrics = compute_metrics(targets_np, predictions_np, num_classes)
    metrics["loss"] = float(sum(losses) / max(len(targets_np), 1))
    return metrics


def predict_loader(model, loader, device) -> np.ndarray:
    model.eval()
    predictions: List[np.ndarray] = []
    with torch.no_grad():
        for inputs, _labels in loader:
            inputs = inputs.to(device, non_blocking=True)
            logits = model(inputs)
            predictions.append(torch.argmax(logits, dim=1).cpu().numpy())
    if not predictions:
        return np.empty((0,), dtype=np.int64)
    return np.concatenate(predictions, axis=0).astype(np.int64, copy=False)


def train_one_run(args, dataset_name: str, run_index: int, output_root: str) -> RunMetrics:
    seed = args.seed + run_index
    set_seed(seed)
    device = torch.device(args.device)

    in_channels, num_classes, split, train_loader, val_loader, test_loader, gt, extractor, dataset_cls = create_loaders(args, dataset_name, seed)
    model = WDSSMamba(
        in_channels=in_channels,
        num_classes=num_classes,
        patch_size=args.patch_size,
        hidden_channels=args.hidden_channels,
        embed_dim=args.embed_dim,
        num_blocks=args.num_blocks,
        d_state=args.d_state,
        d_conv=args.d_conv,
        expand=args.expand,
        dropout=args.dropout,
    ).to(device)

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=args.lr,
        weight_decay=args.weight_decay,
    )
    criterion = torch.nn.CrossEntropyLoss()
    scaler = torch.cuda.amp.GradScaler(enabled=device.type == "cuda")

    best_state = None
    best_val_oa = -1.0
    best_epoch = 0

    run_dir = os.path.join(output_root, f"run_{run_index:02d}_seed_{seed}")
    os.makedirs(run_dir, exist_ok=True)

    print(
        f"[run {run_index + 1}/{args.runs}] seed={seed} "
        f"train={len(split.train_labels)} val={len(split.val_labels)} test={len(split.test_labels)} "
        f"params={count_parameters(model)}"
    )

    start_train = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        for inputs, labels in train_loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.cuda.amp.autocast(enabled=device.type == "cuda"):
                logits = model(inputs)
                loss = criterion(logits, labels)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()

        val_metrics = evaluate(model, val_loader, criterion, device, num_classes)
        if val_metrics["oa"] >= best_val_oa:
            best_val_oa = val_metrics["oa"]
            best_epoch = epoch
            best_state = {key: value.detach().cpu() for key, value in model.state_dict().items()}

        if epoch == 1 or epoch % args.log_interval == 0 or epoch == args.epochs:
            print(
                f"  epoch {epoch:03d} "
                f"val_oa={val_metrics['oa']:.2f} "
                f"val_aa={val_metrics['aa']:.2f} "
                f"val_kappa={val_metrics['kappa']:.2f}"
            )
    train_seconds = time.time() - start_train

    if best_state is None:
        raise RuntimeError("Training did not produce a checkpoint.")
    model.load_state_dict(best_state)
    torch.save(best_state, os.path.join(run_dir, "best.pt"))

    start_eval = time.time()
    test_metrics = evaluate(model, test_loader, criterion, device, num_classes)
    eval_seconds = time.time() - start_eval
    prediction_paths = {}
    if args.save_prediction_map:
        all_coords = np.argwhere(gt > 0).astype(np.int64)
        all_labels = gt[all_coords[:, 0], all_coords[:, 1]].astype(np.int64) - 1
        all_dataset = dataset_cls(extractor, all_coords, all_labels, augment=False)
        all_loader = DataLoader(
            all_dataset,
            batch_size=args.eval_batch_size,
            shuffle=False,
            drop_last=False,
            num_workers=args.num_workers,
            pin_memory=args.device == "cuda",
        )
        all_predictions = predict_loader(model, all_loader, device)
        prediction_paths = common_hsi.save_prediction_outputs(
            output_dir=run_dir,
            dataset=dataset_name,
            model="WD-SSMamba",
            gt=gt,
            predictions=all_predictions,
            coords=all_coords,
            num_classes=num_classes,
            metadata={
                "seed": int(seed),
                "run_index": int(run_index),
                "split_mode": args.split,
                "source": "WD-SSMamba best.pt full labeled-pixel inference",
            },
        )

    if args.split == "paper":
        selection_protocol = "paper_validation_split"
    elif args.houston_official_paper_protocol:
        selection_protocol = "houston_official_paper_protocol"
    elif args.split in UNIFIED_SPLIT_MODES:
        selection_protocol = "common_hsi_unified_split"
    else:
        selection_protocol = "official_train_as_validation"

    summary = {
        "dataset": dataset_name,
        "split_mode": args.split,
        "selection_protocol": selection_protocol,
        "run_index": run_index,
        "seed": seed,
        "best_epoch": best_epoch,
        "patch_size": args.patch_size,
        "num_parameters": count_parameters(model),
        "train_count": int(len(split.train_labels)),
        "val_count": int(len(split.val_labels)),
        "test_count": int(len(split.test_labels)),
        "metrics": test_metrics,
        "train_seconds": train_seconds,
        "eval_seconds": eval_seconds,
        "prediction_labels": str(prediction_paths["labels"]) if prediction_paths else "",
        "prediction_metadata": str(prediction_paths["metadata"]) if prediction_paths else "",
        "prediction_color": str(prediction_paths["color"]) if prediction_paths else "",
    }
    if args.split == "paper" or (args.split == "official" and args.houston_official_paper_protocol and dataset_name == "Houston"):
        summary["paper_target"] = asdict(PAPER_PROTOCOLS[dataset_name])
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)

    return RunMetrics(
        seed=seed,
        best_epoch=best_epoch,
        oa=test_metrics["oa"],
        aa=test_metrics["aa"],
        kappa=test_metrics["kappa"],
        loss=test_metrics["loss"],
        train_seconds=train_seconds,
        eval_seconds=eval_seconds,
    )


def aggregate_results(args, dataset_name: str, run_results: List[RunMetrics], output_root: str):
    def _mean_std(values: List[float]):
        mean_value = statistics.fmean(values)
        std_value = statistics.pstdev(values) if len(values) > 1 else 0.0
        return mean_value, std_value

    oa_values = [item.oa for item in run_results]
    aa_values = [item.aa for item in run_results]
    kappa_values = [item.kappa for item in run_results]

    oa_mean, oa_std = _mean_std(oa_values)
    aa_mean, aa_std = _mean_std(aa_values)
    kappa_mean, kappa_std = _mean_std(kappa_values)

    aggregate = {
        "dataset": dataset_name,
        "split_mode": args.split,
        "runs": [asdict(item) for item in run_results],
        "summary": {
            "oa_mean": oa_mean,
            "oa_std": oa_std,
            "aa_mean": aa_mean,
            "aa_std": aa_std,
            "kappa_mean": kappa_mean,
            "kappa_std": kappa_std,
        },
    }
    if args.split == "paper" or (args.split == "official" and args.houston_official_paper_protocol and dataset_name == "Houston"):
        protocol = PAPER_PROTOCOLS[dataset_name]
        aggregate["paper_target"] = {
            "oa": protocol.expected_oa,
            "aa": protocol.expected_aa,
            "kappa": protocol.expected_kappa,
        }
        aggregate["gap_to_paper"] = {
            "oa": oa_mean - protocol.expected_oa,
            "aa": aa_mean - protocol.expected_aa,
            "kappa": kappa_mean - protocol.expected_kappa,
        }

    with open(os.path.join(output_root, "aggregate.json"), "w", encoding="utf-8") as handle:
        json.dump(aggregate, handle, indent=2)

    message = (
        f"{dataset_name} ({args.split}) | "
        f"OA {oa_mean:.2f}+-{oa_std:.2f} | "
        f"AA {aa_mean:.2f}+-{aa_std:.2f} | "
        f"Kappa {kappa_mean:.2f}+-{kappa_std:.2f}"
    )
    if args.split == "paper" or (args.split == "official" and args.houston_official_paper_protocol and dataset_name == "Houston"):
        protocol = PAPER_PROTOCOLS[dataset_name]
        message += f" | paper OA {protocol.expected_oa:.2f}"
    print(message)


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True, choices=sorted(set(PAPER_PROTOCOLS.keys()) | set(common_hsi.REQUESTED_DATASETS)))
    parser.add_argument("--split", default="auto", choices=["paper", "official", "auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"])
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--official-split-root", default=DEFAULT_OFFICIAL_SPLIT_ROOT)
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--no-train-as-val", action="store_true")
    parser.add_argument(
        "--houston-official-paper-protocol",
        action="store_true",
        help="When used with --dataset Houston --split official, subsample the official train split and split the official test split to match Table IV counts.",
    )
    parser.add_argument("--output-root", default="outputs")
    parser.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--epochs", type=int, default=250)
    parser.add_argument("--patch-size", type=int, default=13)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--eval-batch-size", type=int, default=512)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=0.05)
    parser.add_argument("--dropout", type=float, default=0.1)
    parser.add_argument("--hidden-channels", type=int, default=32)
    parser.add_argument("--embed-dim", type=int, default=64)
    parser.add_argument("--num-blocks", type=int, default=1)
    parser.add_argument("--d-state", type=int, default=4)
    parser.add_argument("--d-conv", type=int, default=4)
    parser.add_argument("--expand", type=int, default=1)
    parser.add_argument("--log-interval", type=int, default=10)
    parser.add_argument("--save-prediction-map", action="store_true")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.embed_dim != args.hidden_channels * 2:
        parser.error("--embed-dim must equal --hidden-channels * 2")
    if args.patch_size <= 0:
        parser.error("--patch-size must be a positive integer")
    if args.split == "official" and args.dataset != "Houston":
        parser.error("--split official is currently supported only for --dataset Houston")
    if args.split in UNIFIED_SPLIT_MODES and args.dataset not in common_hsi.REQUESTED_DATASETS:
        parser.error("--split auto/predefined/stratified_fixed_count supports only the unified requested datasets")
    if args.houston_official_paper_protocol and not (args.dataset == "Houston" and args.split == "official"):
        parser.error("--houston-official-paper-protocol requires --dataset Houston --split official")
    if args.device != "cuda":
        raise RuntimeError("The local SS_Mamba environment requires CUDA for mamba_ssm execution. Use --device cuda.")
    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is not available to PyTorch in this process.")

    if args.split == "paper":
        dataset_output_name = args.dataset
    elif args.split in UNIFIED_SPLIT_MODES:
        dataset_output_name = f"{args.dataset}_{args.split}"
    elif args.houston_official_paper_protocol:
        dataset_output_name = f"{args.dataset}_{args.split}_paper"
    else:
        dataset_output_name = f"{args.dataset}_{args.split}"
    dataset_output_root = os.path.join(args.output_root, dataset_output_name)
    os.makedirs(dataset_output_root, exist_ok=True)

    run_results: List[RunMetrics] = []
    for run_index in range(args.runs):
        run_results.append(train_one_run(args, args.dataset, run_index, dataset_output_root))

    aggregate_results(args, args.dataset, run_results, dataset_output_root)


if __name__ == "__main__":
    main()
