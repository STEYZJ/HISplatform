#!/usr/bin/env python
"""Collect CSPT2 results into the paper-table format.

Prints the OA / AA / kappa x 100 mean +/- std for each dataset and compares
them with the CSPT row currently in the manuscript (Tables VIII-XI), which is
the value set this reproduction is meant to provide.
"""

from __future__ import annotations

import argparse
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RESULT_ROOT = os.path.join(HERE, "result")

# CSPT row currently in the manuscript (Tables VIII-XI), mean +/- std.
PAPER_CSPT_ROW = {
    "PaviaU": {"OA": (94.71, 3.44), "AA": (93.90, 7.07), "Kappa": (93.10, 4.46)},
    "Botswana": {"OA": (98.19, 1.86), "AA": (97.25, 2.95), "Kappa": (98.04, 2.02)},
    "KSC": {"OA": (97.25, 3.34), "AA": (96.74, 2.99), "Kappa": (96.94, 3.69)},
    "WHU-Hi-LongKou": {"OA": (96.68, 0.07), "AA": (87.23, 0.04), "Kappa": (95.63, 0.09)},
}
TABLE_ORDER = [
    ("VIII", "PaviaU"),
    ("IX", "Botswana"),
    ("X", "KSC"),
    ("XI", "WHU-Hi-LongKou"),
]


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _aggregate_from_runs(dataset_dir: str) -> dict:
    """Fallback for partially finished runs (no aggregate.json yet)."""
    import numpy as np

    run_dirs = sorted(
        name for name in os.listdir(dataset_dir) if name.startswith("run_")
    )
    summaries = []
    for name in run_dirs:
        path = os.path.join(dataset_dir, name, "summary.json")
        if os.path.isfile(path):
            summaries.append(load_json(path))
    if not summaries:
        raise RuntimeError(f"no run summaries under {dataset_dir}")

    def stats(metric):
        values = np.asarray([float(item[metric]) for item in summaries])
        return {
            "mean": float(values.mean()),
            "std": float(values.std(ddof=0)),
            "min": float(values.min()),
            "max": float(values.max()),
            "n": int(values.size),
        }

    first = summaries[0]
    aggregate = {
        "dataset": first["dataset"],
        "n_runs": len(summaries),
        "OA": stats("OA"),
        "AA": stats("AA"),
        "Kappa": stats("Kappa"),
        "num_params": first.get("num_params"),
        "test_count": first.get("test_count"),
        "val_count": first.get("val_count"),
        "train_count": first.get("train_count"),
        "selection_mode": first.get("selection_mode"),
        "split_seeds": [item.get("split_seed") for item in summaries],
        "runs": [
            {
                "run_index": item.get("run_index"),
                "split_seed": item.get("split_seed"),
                "selected_epoch": item.get("selected_epoch"),
                "OA": item.get("OA"),
                "AA": item.get("AA"),
                "Kappa": item.get("Kappa"),
            }
            for item in summaries
        ],
        "partial": True,
    }
    return aggregate


def load_aggregates(result_root: str, run_id: str) -> dict:
    run_dir = os.path.join(result_root, run_id)
    if not os.path.isdir(run_dir):
        raise FileNotFoundError(f"run directory not found: {run_dir}")
    aggregates = {}
    for name in sorted(os.listdir(run_dir)):
        dataset_dir = os.path.join(run_dir, name)
        if not os.path.isdir(dataset_dir):
            continue
        path = os.path.join(dataset_dir, "aggregate.json")
        if os.path.isfile(path):
            aggregates[name] = load_json(path)
        else:
            try:
                aggregates[name] = _aggregate_from_runs(dataset_dir)
            except RuntimeError:
                continue
    if not aggregates:
        raise RuntimeError(f"no aggregate.json / run summaries found under {run_dir}")
    return aggregates


def format_cell(aggregate, metric):
    stats = aggregate[metric]
    return f"{stats['mean']:.2f} ± {stats['std']:.2f}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result-root", default=DEFAULT_RESULT_ROOT)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--json-out", default=None,
                        help="Optional path to write the collected table as JSON.")
    args = parser.parse_args(argv)

    aggregates = load_aggregates(args.result_root, args.run_id)
    print(f"run_id = {args.run_id}")
    print(f"result_root = {args.result_root}\n")

    header = ("| Table | Dataset | n | OA (%) | AA (%) | kappa x 100 | "
              "paper CSPT OA | paper CSPT AA | paper CSPT kappa |")
    print(header)
    print("|---|---|---:|---|---|---|---|---|---|")
    collected = {}
    for table, dataset in TABLE_ORDER:
        if dataset not in aggregates:
            print(f"| {table} | {dataset} | - | MISSING | MISSING | MISSING | - | - | - |")
            continue
        aggregate = aggregates[dataset]
        paper = PAPER_CSPT_ROW.get(dataset, {})
        paper_cells = []
        for metric in ("OA", "AA", "Kappa"):
            if metric in paper:
                paper_cells.append(f"{paper[metric][0]:.2f} ± {paper[metric][1]:.2f}")
            else:
                paper_cells.append("-")
        print(
            f"| {table} | {dataset} | {aggregate['n_runs']} | "
            f"{format_cell(aggregate, 'OA')} | {format_cell(aggregate, 'AA')} | "
            f"{format_cell(aggregate, 'Kappa')} | "
            + " | ".join(paper_cells) + " |"
        )
        collected[dataset] = {
            "table": table,
            "n_runs": aggregate["n_runs"],
            "OA": aggregate["OA"],
            "AA": aggregate["AA"],
            "Kappa": aggregate["Kappa"],
            "split_seeds": aggregate.get("split_seeds"),
            "num_params": aggregate.get("num_params"),
            "test_count": aggregate.get("test_count"),
            "selection_mode": aggregate.get("selection_mode"),
            "paper_cspt_row": paper,
        }

    print("\n# directly usable paper cells (mean ± population std, n=10)")
    for table, dataset in TABLE_ORDER:
        if dataset in collected:
            entry = collected[dataset]
            print(
                f"Table {table} {dataset}: "
                f"OA {entry['OA']['mean']:.2f} ± {entry['OA']['std']:.2f} | "
                f"AA {entry['AA']['mean']:.2f} ± {entry['AA']['std']:.2f} | "
                f"kappa {entry['Kappa']['mean']:.2f} ± {entry['Kappa']['std']:.2f}"
            )

    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(collected, handle, ensure_ascii=False, indent=2)
        print(f"\nwrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
