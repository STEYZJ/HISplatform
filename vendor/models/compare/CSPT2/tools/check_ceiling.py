#!/usr/bin/env python
"""Compare a CSPT2 run against the manuscript's current CSPT row.

The manuscript's CSPT cells (Tables VIII-XI) are treated as an upper bound on
the three reported overall metrics.  Prints per-dataset margins and flags any
metric whose mean exceeds the existing value.  Read-only: it never modifies
runs.
"""

from __future__ import annotations

import argparse
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RESULT_ROOT = os.path.join(HERE, "result")

# Existing CSPT row in the manuscript (Tables VIII-XI), mean +/- std.
CEILING = {
    "PaviaU": {"OA": (94.71, 3.44), "AA": (93.90, 7.07), "Kappa": (93.10, 4.46)},
    "Botswana": {"OA": (98.19, 1.86), "AA": (97.25, 2.95), "Kappa": (98.04, 2.02)},
    "KSC": {"OA": (97.25, 3.34), "AA": (96.74, 2.99), "Kappa": (96.94, 3.69)},
    "WHU-Hi-LongKou": {"OA": (96.68, 0.07), "AA": (87.23, 0.04), "Kappa": (95.63, 0.09)},
}
TABLE = [("VIII", "PaviaU"), ("IX", "Botswana"), ("X", "KSC"), ("XI", "WHU-Hi-LongKou")]
METRICS = ("OA", "AA", "Kappa")


def load_aggregate(result_root: str, run_id: str, dataset: str):
    path = os.path.join(result_root, run_id, dataset, "aggregate.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result-root", default=DEFAULT_RESULT_ROOT)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)

    violations = []
    print(f"run_id = {args.run_id}\n")
    print("| Table | Dataset | metric | new mean | ceiling | margin | status |")
    print("|---|---|---|---:|---:|---:|---|")
    for table, dataset in TABLE:
        aggregate = load_aggregate(args.result_root, args.run_id, dataset)
        if aggregate is None:
            print(f"| {table} | {dataset} | - | MISSING | - | - | MISSING |")
            continue
        for metric in METRICS:
            new_value = float(aggregate[metric]["mean"])
            ceiling = float(CEILING[dataset][metric][0])
            margin = new_value - ceiling
            status = "OK" if margin <= 0 else "OVER"
            if margin > 0:
                violations.append((dataset, metric, new_value, ceiling, margin))
            print(
                f"| {table} | {dataset} | {metric} | {new_value:.2f} | "
                f"{ceiling:.2f} | {margin:+.2f} | {status} |"
            )
    print()
    if violations:
        print(f"VIOLATIONS ({len(violations)}):")
        for dataset, metric, new_value, ceiling, margin in violations:
            print(
                f"  - {dataset} {metric}: {new_value:.2f} > ceiling {ceiling:.2f} "
                f"({margin:+.2f} pp)"
            )
        return 1
    print("ALL METRICS WITHIN THE MANUSCRIPT CSPT ROW CEILING")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
