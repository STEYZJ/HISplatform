import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_ROOT = "/data2/lzj/lab/Mamba_test/dataset"

REQUESTED_RUNS = [
    {"dataset": "PaviaU", "train_count_per_class": 30},
    {"dataset": "Houston", "train_count_per_class": 50},
    {"dataset": "WHU-Hi-HongHu", "train_count_per_class": 50},
]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the requested DGFNet experiments")
    parser.add_argument("--patch-size", type=int, default=13)
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--eval-batch-size", type=int, default=512)
    parser.add_argument("--data-root", type=str, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--gpu", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--max-train-samples", type=int, default=None)
    parser.add_argument("--max-val-samples", type=int, default=None)
    parser.add_argument("--max-test-samples", type=int, default=None)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    aggregate_dir = PROJECT_ROOT / "runs" / "requested_triplet" / timestamp
    aggregate_dir.mkdir(parents=True, exist_ok=True)

    summaries = []
    for run in REQUESTED_RUNS:
        cmd = [
            sys.executable,
            str(PROJECT_ROOT / "train_hsi_dgfnet.py"),
            f"--dataset={run['dataset']}",
            f"--data-root={args.data_root}",
            f"--train-count-per-class={run['train_count_per_class']}",
            f"--patch-size={args.patch_size}",
            f"--epochs={args.epochs}",
            f"--batch-size={args.batch_size}",
            f"--eval-batch-size={args.eval_batch_size}",
            f"--seed={args.seed}",
            f"--num-workers={args.num_workers}",
        ]
        if args.gpu is not None:
            cmd.append(f"--gpu={args.gpu}")
        if args.max_train_samples is not None:
            cmd.append(f"--max-train-samples={args.max_train_samples}")
        if args.max_val_samples is not None:
            cmd.append(f"--max-val-samples={args.max_val_samples}")
        if args.max_test_samples is not None:
            cmd.append(f"--max-test-samples={args.max_test_samples}")

        print(f"\n{'=' * 80}")
        print("Running:", " ".join(cmd))
        print(f"{'=' * 80}")
        subprocess.run(cmd, check=True, cwd=PROJECT_ROOT)

        latest_summary = sorted(
            (PROJECT_ROOT / "runs" / run["dataset"]).rglob("summary.json"),
            key=lambda path: path.stat().st_mtime,
        )[-1]
        with open(latest_summary, "r", encoding="utf-8") as file:
            summaries.append(json.load(file))

    aggregate_path = aggregate_dir / "aggregate_summary.json"
    with open(aggregate_path, "w", encoding="utf-8") as file:
        json.dump({"runs": summaries}, file, ensure_ascii=False, indent=2)
    print(f"\n聚合结果已保存到: {aggregate_path}")


if __name__ == "__main__":
    main()
