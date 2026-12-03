#!/usr/bin/env python
"""CLI entry point for the CSPT2 reproduction.

Examples
--------
Unified protocol, 4 datasets, 10 runs each (what the paper tables need)::

    python train.py --datasets Botswana,PaviaU,KSC,WHU-Hi-LongKou \
        --run-id cspt2_unified_patch13_20261026 \
        --epochs 500 --runs 10 --batch-size 200 --augment

Single smoke run::

    python train.py --datasets Botswana --run-id cspt2_smoke \
        --epochs 50 --runs 1

Replay a recorded split exactly::

    python train.py --datasets Botswana --run-id cspt2_replay --runs 1 \
        --split-seed-mode fixed --split-seed <recorded split_seed>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from cspt2 import data as data_module  # noqa: E402
from cspt2.train import TrainConfig, run_dataset  # noqa: E402

DEFAULT_RESULT_ROOT = os.path.join(HERE, "result")


def parse_datasets(value: str):
    datasets = [item.strip() for item in str(value).split(",") if item.strip()]
    if not datasets:
        raise argparse.ArgumentTypeError("at least one dataset is required")
    return [data_module.normalize_dataset_name(item) for item in datasets]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CSPT2: independent CP-Transformer reproduction (Mamba_test data protocol)."
    )
    parser.add_argument("--datasets", type=parse_datasets, required=True,
                        help="Comma-separated dataset names: Botswana, PaviaU, KSC, WHU-Hi-LongKou.")
    parser.add_argument("--data-root", default=data_module.DEFAULT_DATA_ROOT,
                        help=f"HSI data root (default: {data_module.DEFAULT_DATA_ROOT}).")
    parser.add_argument("--result-root", default=DEFAULT_RESULT_ROOT,
                        help=f"Result root directory (default: {DEFAULT_RESULT_ROOT}).")
    parser.add_argument("--run-id", default=None,
                        help="Run identifier (a timestamped id is generated when omitted).")
    parser.add_argument("--patch-size", type=int, default=data_module.DEFAULT_PATCH_SIZE)
    parser.add_argument("--epochs", type=int, default=500)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--eval-batch-size", type=int, default=None,
                        help="Evaluation batch size; must equal --batch-size (SSFA batch coupling).")
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--weight-decay", type=float, default=1e-6)
    parser.add_argument("--dropout", type=float, default=0.3)
    parser.add_argument("--augment", dest="augment", action="store_true", default=True,
                        help="Dihedral-8 augmentation of training patches (default: on).")
    parser.add_argument("--no-augment", dest="augment", action="store_false")
    parser.add_argument("--num-workers", type=int, default=8)
    parser.add_argument("--model-seed", type=int, default=49)
    parser.add_argument("--split-seed-mode", choices=("random", "fixed"), default="random",
                        help="random: fresh split seed per repetition (Mamba_test default); "
                             "fixed: deterministic replay from --split-seed.")
    parser.add_argument("--split-seed", type=int, default=None,
                        help="Base split seed for --split-seed-mode fixed (integer).")
    parser.add_argument("--selection-mode", choices=("auto", "val", "final"), default="auto",
                        help="auto: val OA when the split has a val set, final epoch otherwise.")
    parser.add_argument("--num-stages", type=int, default=4)
    parser.add_argument("--num-hibs", type=int, default=3)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--normalize", choices=("minmax", "none"), default="minmax")
    parser.add_argument("--log-interval", type=int, default=10)
    parser.add_argument("--start-run", type=int, default=0,
                        help="Resume from this run index (0-based).")
    parser.add_argument("--overwrite", action="store_true",
                        help="Re-run even when a completed summary already exists.")
    parser.add_argument("--save-split", action="store_true",
                        help="Persist every run's split as split.npz (audit trail).")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    eval_batch_size = args.batch_size if args.eval_batch_size is None else args.eval_batch_size
    if eval_batch_size != args.batch_size:
        print(
            "ERROR: --eval-batch-size must equal --batch-size: the reproduced SSFA "
            "computes attention across the batch dimension (paper Eq. (8)), so OA "
            "depends on the evaluation batch size and numbers from different "
            "evaluation batch sizes are not comparable.",
            file=sys.stderr,
        )
        return 2
    if args.epochs <= 0 or args.runs <= 0 or args.batch_size <= 0:
        print("ERROR: --epochs, --runs and --batch-size must be positive", file=sys.stderr)
        return 2
    if args.split_seed_mode == "fixed" and args.split_seed is None:
        print("ERROR: --split-seed-mode fixed requires --split-seed", file=sys.stderr)
        return 2

    run_id = args.run_id or f"cspt2_unified_patch{args.patch_size}_{datetime.now():%Y%m%d_%H%M%S}"

    config = TrainConfig(
        dataset="unused",
        data_root=args.data_root,
        patch_size=args.patch_size,
        epochs=args.epochs,
        batch_size=args.batch_size,
        eval_batch_size=eval_batch_size,
        lr=args.lr,
        weight_decay=args.weight_decay,
        dropout=args.dropout,
        augment=args.augment,
        num_workers=args.num_workers,
        model_seed=args.model_seed,
        split_seed=args.split_seed,
        split_seed_mode=args.split_seed_mode,
        num_runs=args.runs,
        selection_mode=args.selection_mode,
        num_stages=args.num_stages,
        num_hibs=args.num_hibs,
        device=args.device,
        log_interval=args.log_interval,
        normalize=args.normalize,
    )

    print("CSPT2 independent reproduction of CP-Transformer (TGRS 2025)", flush=True)
    print(f"run_id={run_id} datasets={args.datasets} epochs={args.epochs} runs={args.runs} "
          f"batch={args.batch_size} eval_batch={eval_batch_size} "
          f"split_mode=reference_protocol split_seed_mode={args.split_seed_mode} "
          f"model_seed={args.model_seed} selection={args.selection_mode} "
          f"augment={args.augment} patch={args.patch_size}", flush=True)
    print(f"result_root={args.result_root}", flush=True)

    aggregates = {}
    for dataset in args.datasets:
        print(f"\n=== {dataset} ===", flush=True)
        aggregates[dataset] = run_dataset(
            config,
            dataset,
            output_root=args.result_root,
            run_id=run_id,
            start_run=args.start_run,
            overwrite=args.overwrite,
            save_split=args.save_split,
        )

    summary_path = os.path.join(args.result_root, run_id, "summary_all_datasets.json")
    os.makedirs(os.path.dirname(summary_path), exist_ok=True)
    with open(summary_path, "w", encoding="utf-8") as handle:
        json.dump(aggregates, handle, ensure_ascii=False, indent=2)
    print(f"\nwrote {summary_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
