#!/usr/bin/env python3
"""Train the paper-derived CP-Transformer/CSPT reproduction baseline.

Protocol conventions (aligned with the Mamba_test main model):

* data split: shared ``common_hsi`` reference protocol (same per-class
  train/val/test counts as the main model).  For every repetition a **fresh
  random split seed** is drawn from system entropy and recorded, exactly like
  ``--split-seed-mode random`` in the main pipeline.  The split construction
  itself is not modified here.
* model initialisation: one **fixed** model seed for every repetition
  (default 49, like ``DEFAULT_SEED`` of the main pipeline).
* checkpoint selection: ``auto`` selects the best epoch on the validation split
  when the protocol defines one (Botswana / KSC / WHU-Hi-LongKou), and uses the
  final epoch when there is no validation split (PaviaU reference protocol),
  matching the main model's ``val`` / ``final`` training protocols.
* evaluation batch: defaults to the training batch (paper setting: 200).  The
  SSFA module computes attention across the batch dimension (paper Eq. 8), so
  the evaluation batch size is a semantic hyper-parameter; do not evaluate with
  a different batch size than the paper's if results are to be compared.
"""
import argparse
import json
import os
import random
import statistics
import time
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch

from cspt.data import (
    PAPER_DATASETS,
    create_loaders,
    default_patch_size,
    prepare_data,
    save_split_npz,
    split_fingerprint,
)
from cspt.metrics import compute_metrics
from cspt.model import CPTransformer, count_parameters

SPLIT_SEED_MODES = ("random", "seed", "fixed")
SELECTION_MODES = ("auto", "val", "final")


@dataclass
class RunResult:
    seed: int  # model / initialisation seed (kept for backward compatibility)
    split_seed: int
    model_seed: int
    selection_mode: str
    best_epoch: int
    best_selection_metric: Optional[float]
    oa: float
    aa: float
    kappa: float
    loss: float
    train_seconds: float
    eval_seconds: float


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def resolve_model_seed(args: argparse.Namespace) -> int:
    """Model initialisation seed: one fixed value for every repetition."""
    return int(args.model_seed if args.model_seed is not None else args.seed)


def resolve_split_seed(args: argparse.Namespace, run_index: int) -> int:
    """Split seed for repetition ``run_index``.

    * ``random`` : draw fresh system entropy (main-model ``split-seed-mode
      random`` behaviour); the entropy is recorded in the run summary so the
      exact split can be replayed with ``--split-seed-mode fixed``.
    * ``seed``   : reproducible sequence ``base + run_index`` (legacy CSPT).
    * ``fixed``  : the same explicit/base seed for every run (debugging).
    """
    mode = str(args.split_seed_mode).strip().lower()
    if mode not in SPLIT_SEED_MODES:
        raise ValueError(f"split_seed_mode must be one of {SPLIT_SEED_MODES}, got {mode!r}")
    base = int(args.split_seed if args.split_seed is not None else args.seed)
    if mode == "random":
        return int(np.random.SeedSequence().entropy)
    if mode == "seed":
        return base + int(run_index)
    return base


def resolve_selection_mode(requested: str, has_validation: bool) -> str:
    """Resolve ``auto`` to ``val`` / ``final`` and validate the request."""
    requested = str(requested).strip().lower()
    if requested not in SELECTION_MODES:
        raise ValueError(f"selection_mode must be one of {SELECTION_MODES}, got {requested!r}")
    if requested == "auto":
        return "val" if has_validation else "final"
    if requested == "val" and not has_validation:
        raise ValueError("selection_mode=val requires a non-empty validation split.")
    return requested


def evaluate(model, loader, criterion, device, num_classes: int) -> Dict[str, object]:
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
            predictions.append(logits.argmax(dim=1).cpu().numpy())
            targets.append(labels.cpu().numpy())
    if not targets:
        raise RuntimeError("Evaluation loader produced no samples.")
    targets_np = np.concatenate(targets, axis=0)
    predictions_np = np.concatenate(predictions, axis=0)
    metrics = compute_metrics(targets_np, predictions_np, num_classes)
    metrics["loss"] = float(sum(losses) / max(len(targets_np), 1))
    return metrics


def _state_cpu(model) -> Dict[str, torch.Tensor]:
    return {key: value.detach().cpu() for key, value in model.state_dict().items()}


def train_one_run(args, run_index: int, output_root: str) -> RunResult:
    model_seed = resolve_model_seed(args)
    split_seed = resolve_split_seed(args, run_index)
    device = torch.device(args.device)
    eval_batch_size = int(args.eval_batch_size if args.eval_batch_size else args.batch_size)
    if eval_batch_size != int(args.batch_size):
        print(
            f"WARNING: eval_batch_size={eval_batch_size} differs from train batch_size={args.batch_size}. "
            "The SSFA attention is computed across the batch dimension (paper Eq. 8), so CSPT predictions "
            "(and OA) depend on the evaluation batch size; the paper uses batch size 200 for all phases."
        )

    # ---- data split: unchanged construction, seed source follows Mamba_test ----
    prepared = prepare_data(
        dataset=args.dataset,
        protocol=args.protocol,
        split_mode=args.split_mode,
        data_root=args.data_root,
        seed=split_seed,
        patch_size=args.patch_size,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        val_ratio=args.val_ratio,
        use_train_as_val=bool(args.allow_train_as_val),
        max_train_samples=args.max_train_samples,
        max_val_samples=args.max_val_samples,
        max_test_samples=args.max_test_samples,
        paper_train_count=args.paper_train_count,
        paper_val_ratio=args.paper_val_ratio,
    )
    prepared.split.metadata["split_seed"] = int(split_seed)
    prepared.split.metadata["split_seed_mode"] = str(args.split_seed_mode)
    split_info = split_fingerprint(prepared.split)
    has_validation = prepared.split.val_labels.size > 0
    selection_mode = resolve_selection_mode(args.selection_mode, has_validation)

    train_loader, val_loader, test_loader = create_loaders(
        prepared,
        batch_size=args.batch_size,
        eval_batch_size=eval_batch_size,
        num_workers=args.num_workers,
        augment=args.augment,
        pin_memory=device.type == "cuda",
        allow_train_as_val=bool(args.allow_train_as_val),
    )

    # ---- model init: fixed across repetitions, after the data split ----
    set_seed(model_seed)
    if args.deterministic:
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
    model = CPTransformer(
        in_channels=prepared.in_channels,
        num_classes=prepared.num_classes,
        dropout=args.dropout,
    ).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    criterion = torch.nn.CrossEntropyLoss()
    scaler = torch.cuda.amp.GradScaler(enabled=device.type == "cuda" and args.amp)

    run_dir = os.path.join(output_root, f"run_{run_index:02d}_split_{split_seed}_model_{model_seed}")
    os.makedirs(run_dir, exist_ok=True)
    if args.save_split:
        save_split_npz(prepared.split, os.path.join(run_dir, "split.npz"))
    print(
        f"[run {run_index + 1}/{args.runs}] model_seed={model_seed} split_seed={split_seed} "
        f"split_mode={prepared.split.metadata.get('split_mode')} selection={selection_mode} "
        f"dataset={prepared.dataset} protocol={args.protocol} "
        f"train={len(prepared.split.train_labels)} val={len(prepared.split.val_labels)} "
        f"test={len(prepared.split.test_labels)} patch={prepared.patch_size} "
        f"eval_batch={eval_batch_size} params={count_parameters(model)}"
    )

    best_state = None
    best_epoch = 0
    best_selection_metric = -1.0
    start_train = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        for inputs, labels in train_loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.cuda.amp.autocast(enabled=device.type == "cuda" and args.amp):
                logits = model(inputs)
                loss = criterion(logits, labels)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()

        should_evaluate = val_loader is not None and (
            selection_mode == "val" or epoch == 1 or epoch % args.log_interval == 0 or epoch == args.epochs
        )
        if should_evaluate:
            val_metrics = evaluate(model, val_loader, criterion, device, prepared.num_classes)
            if selection_mode == "val" and float(val_metrics["oa"]) >= best_selection_metric:
                best_selection_metric = float(val_metrics["oa"])
                best_epoch = epoch
                best_state = _state_cpu(model)
            if epoch == 1 or epoch % args.log_interval == 0 or epoch == args.epochs:
                print(
                    f"  epoch={epoch:03d} val_oa={val_metrics['oa']:.2f} "
                    f"val_aa={val_metrics['aa']:.2f} val_kappa={val_metrics['kappa']:.2f} "
                    f"loss={val_metrics['loss']:.4f}"
                )
        elif epoch == 1 or epoch % args.log_interval == 0 or epoch == args.epochs:
            print(f"  epoch={epoch:03d} (no validation split: evaluating final weights only)")
    train_seconds = time.time() - start_train

    if selection_mode == "val":
        if best_state is None:
            raise RuntimeError("Validation-based selection did not produce a checkpoint.")
        model.load_state_dict(best_state)
        final_state = best_state
    else:
        best_epoch = int(args.epochs)
        best_selection_metric = None
        final_state = _state_cpu(model)
    torch.save(final_state, os.path.join(run_dir, "best.pt"))

    start_eval = time.time()
    test_metrics = evaluate(model, test_loader, criterion, device, prepared.num_classes)
    eval_seconds = time.time() - start_eval
    summary = {
        "dataset": prepared.dataset,
        "protocol": args.protocol,
        "split_mode": prepared.split.metadata.get("split_mode"),
        "run_index": run_index,
        "seed": int(model_seed),
        "model_seed": int(model_seed),
        "split_seed": int(split_seed),
        "split_seed_mode": str(args.split_seed_mode),
        "selection_mode": selection_mode,
        "best_epoch": best_epoch,
        "epochs": int(args.epochs),
        "batch_size": int(args.batch_size),
        "eval_batch_size": int(eval_batch_size),
        "patch_size": prepared.patch_size,
        "num_parameters": count_parameters(model),
        "train_count": int(len(prepared.split.train_labels)),
        "val_count": int(len(prepared.split.val_labels)),
        "test_count": int(len(prepared.split.test_labels)),
        "split_metadata": prepared.split.metadata,
        "split_fingerprint": split_info,
        "metrics": test_metrics,
        "train_seconds": train_seconds,
        "eval_seconds": eval_seconds,
    }
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)

    return RunResult(
        seed=model_seed,
        split_seed=int(split_seed),
        model_seed=model_seed,
        selection_mode=selection_mode,
        best_epoch=best_epoch,
        best_selection_metric=best_selection_metric,
        oa=float(test_metrics["oa"]),
        aa=float(test_metrics["aa"]),
        kappa=float(test_metrics["kappa"]),
        loss=float(test_metrics["loss"]),
        train_seconds=train_seconds,
        eval_seconds=eval_seconds,
    )


def aggregate_results(args, run_results: List[RunResult], output_root: str) -> None:
    def mean_std(values: List[float]):
        return statistics.fmean(values), statistics.pstdev(values) if len(values) > 1 else 0.0

    oa_mean, oa_std = mean_std([item.oa for item in run_results])
    aa_mean, aa_std = mean_std([item.aa for item in run_results])
    kappa_mean, kappa_std = mean_std([item.kappa for item in run_results])
    aggregate = {
        "dataset": args.dataset,
        "model": "CSPT",
        "model_display_name": "CSPT (paper-derived reproduction baseline)",
        "implementation_type": "paper-derived reproduction baseline",
        "protocol": args.protocol,
        "split_mode": args.split_mode if args.protocol == "unified" else "paper",
        "split_seed_mode": str(args.split_seed_mode),
        "model_seed": resolve_model_seed(args),
        "selection_mode": run_results[0].selection_mode if run_results else None,
        "eval_batch_size": int(args.eval_batch_size if args.eval_batch_size else args.batch_size),
        "runs": [asdict(item) for item in run_results],
        "summary": {
            "oa_mean": oa_mean,
            "oa_std": oa_std,
            "aa_mean": aa_mean,
            "aa_std": aa_std,
            "kappa_mean": kappa_mean,
            "kappa_std": kappa_std,
        },
        "config": vars(args),
    }
    with open(os.path.join(output_root, "aggregate.json"), "w", encoding="utf-8") as handle:
        json.dump(aggregate, handle, indent=2)
    print(
        f"CSPT paper-derived baseline {args.dataset} ({aggregate['split_mode']}) | "
        f"OA {oa_mean:.2f}+-{oa_std:.2f} | "
        f"AA {aa_mean:.2f}+-{aa_std:.2f} | "
        f"Kappa {kappa_mean:.2f}+-{kappa_std:.2f}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train a paper-derived CP-Transformer/CSPT reproduction baseline.")
    parser.add_argument("--protocol", choices=["unified", "paper"], default="unified")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--data-root", default="/data2/lzj/lab/Mamba_test/dataset")
    parser.add_argument("--output-root", default="outputs")
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu", choices=["cuda", "cpu"])
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--seed", type=int, default=49,
                        help="Global/model seed. Model initialisation is identical for every repetition.")
    parser.add_argument("--model-seed", type=int, default=None,
                        help="Override the model-initialisation seed (default: --seed).")
    parser.add_argument("--split-seed-mode", choices=list(SPLIT_SEED_MODES), default="random",
                        help="Data-split seed policy. 'random' = fresh system entropy per run (Mamba_test reference "
                             "protocol convention); 'seed' = --split-seed/--seed + run_index (legacy CSPT); "
                             "'fixed' = same seed for every run (debug).")
    parser.add_argument("--split-seed", type=int, default=None,
                        help="Base/explicit split seed used by 'seed'/'fixed' modes. For replay of a recorded "
                             "run: --split-seed-mode fixed --split-seed <recorded split_seed>.")
    parser.add_argument("--selection-mode", choices=list(SELECTION_MODES), default="auto",
                        help="Checkpoint selection: auto = val if a validation split exists else final epoch "
                             "(mirrors Mamba_test val/final protocols); val; final.")
    parser.add_argument("--eval-batch-size", type=int, default=None,
                        help="Evaluation batch size (default: --batch-size, i.e. the paper's 200). "
                             "SSFA is batch-coupled, so this is a semantic hyper-parameter.")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--weight-decay", type=float, default=1e-6)
    parser.add_argument("--dropout", type=float, default=0.3)
    parser.add_argument("--patch-size", type=int, default=None)
    parser.add_argument("--augment", action="store_true")
    parser.add_argument("--amp", action="store_true")
    parser.add_argument("--deterministic", action="store_true",
                        help="Enable cuDNN deterministic algorithms (slower; use for bitwise reproduction).")
    parser.add_argument("--log-interval", type=int, default=10)
    parser.add_argument("--save-split", action="store_true",
                        help="Write run_XX/split.npz with the exact train/val/test coordinates.")
    parser.add_argument(
        "--split-mode",
        choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"],
        default="auto",
    )
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--allow-train-as-val", action="store_true",
                        help="Debug only: fall back to train split when no validation split exists.")
    parser.add_argument("--no-train-as-val", action="store_true",
                        help="Deprecated / no-op: validation fallback is off by default now.")
    parser.add_argument("--paper-train-count", type=int, default=20)
    parser.add_argument("--paper-val-ratio", type=float, default=0.05)
    parser.add_argument("--max-train-samples", type=int, default=0)
    parser.add_argument("--max-val-samples", type=int, default=0)
    parser.add_argument("--max-test-samples", type=int, default=0)
    parser.add_argument("--fixed-seed", action="store_true",
                        help="Debug only: equivalent to --split-seed-mode fixed with seed=--seed.")
    return parser


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.patch_size is None:
        args.patch_size = default_patch_size(args.protocol)
    if args.patch_size <= 0:
        parser.error("--patch-size must be positive")
    if args.runs <= 0:
        parser.error("--runs must be positive")
    if args.epochs <= 0:
        parser.error("--epochs must be positive")
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")
    if args.eval_batch_size is not None and args.eval_batch_size <= 0:
        parser.error("--eval-batch-size must be positive")
    if args.split_seed_mode not in SPLIT_SEED_MODES:
        parser.error(f"--split-seed-mode must be one of {SPLIT_SEED_MODES}")
    if args.selection_mode not in SELECTION_MODES:
        parser.error(f"--selection-mode must be one of {SELECTION_MODES}")
    if args.fixed_seed:
        if args.split_seed_mode != "fixed":
            print("WARNING: --fixed-seed is deprecated; using --split-seed-mode fixed.")
        args.split_seed_mode = "fixed"
    if args.protocol == "unified":
        import common_hsi
        from common_hsi.data import normalize_dataset_name

        if normalize_dataset_name(args.dataset) not in common_hsi.REQUESTED_DATASETS:
            parser.error("--protocol unified supports only common_hsi requested datasets")
    else:
        normalized = args.dataset.strip().lower().replace(" ", "")
        if normalized not in {"indianpines", "indian_pines", "indian-pines", "indian", "houston", "ksc", "botswana"}:
            parser.error(f"--protocol paper supports only {sorted(PAPER_DATASETS)}")
    if args.device == "cuda" and not torch.cuda.is_available():
        parser.error("--device cuda was requested but CUDA is not available")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    validate_args(parser, args)
    os.makedirs(args.output_root, exist_ok=True)
    config_path = os.path.join(args.output_root, "config.json")
    if os.path.exists(config_path):
        # Keep the previous config instead of silently overwriting run provenance.
        backup_index = 1
        while os.path.exists(f"{config_path}.prev{backup_index:02d}"):
            backup_index += 1
        os.replace(config_path, f"{config_path}.prev{backup_index:02d}")
    with open(config_path, "w", encoding="utf-8") as handle:
        json.dump(vars(args), handle, indent=2)

    results = [train_one_run(args, run_index, args.output_root) for run_index in range(args.runs)]
    aggregate_results(args, results, args.output_root)


if __name__ == "__main__":
    main()
