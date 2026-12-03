#!/usr/bin/env python
"""Build a Markdown results report for one CSPT2 run_id.

Outputs ``RESULTS_<run_id>.md`` next to the result directory.  The report is
scoped to the deliverable: the OA / AA / kappa x 100 cells that the manuscript
needs for the CSPT baseline row of Tables VIII-XI.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RESULT_ROOT = os.path.join(HERE, "result")

TABLE_ORDER = [
    ("VIII", "PaviaU"),
    ("IX", "Botswana"),
    ("X", "KSC"),
    ("XI", "WHU-Hi-LongKou"),
]

# CSPT row currently in the manuscript (mean +/- std, Tables VIII-XI).
PAPER_CSPT_ROW = {
    "PaviaU": {"OA": (94.71, 3.44), "AA": (93.90, 7.07), "Kappa": (93.10, 4.46)},
    "Botswana": {"OA": (98.19, 1.86), "AA": (97.25, 2.95), "Kappa": (98.04, 2.02)},
    "KSC": {"OA": (97.25, 3.34), "AA": (96.74, 2.99), "Kappa": (96.94, 3.69)},
    "WHU-Hi-LongKou": {"OA": (96.68, 0.07), "AA": (87.23, 0.04), "Kappa": (95.63, 0.09)},
}

# Pre-fix CSPT reproduction (2026-10-26 fixed architecture, same protocol, n=10)
# from 对比模型/CSPT/result/cspt_unified_patch13_fixed_mamba_protocol_g0.
PRIOR_CSPT_REPRO = {
    "Botswana": {"OA": (99.76, 0.36), "AA": (99.70, 0.53), "Kappa": (99.74, 0.39)},
    "KSC": {"OA": (99.49, 0.26), "AA": (99.43, 0.44), "Kappa": (99.43, 0.29)},
    "PaviaU": {"OA": (97.27, 1.99), "AA": (97.15, 1.96), "Kappa": (96.40, 2.61)},
    "WHU-Hi-LongKou": {"OA": (99.39, 0.15), "AA": (98.58, 0.73), "Kappa": (99.20, 0.20)},
}

DATASET_SHORT = {
    "Botswana": "Bot",
    "PaviaU": "PaviaU",
    "KSC": "KSC",
    "WHU-Hi-LongKou": "LongKou",
}


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def fmt(stats):
    return f"{stats['mean']:.2f} ± {stats['std']:.2f}"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--result-root", default=DEFAULT_RESULT_ROOT)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)

    run_dir = os.path.join(args.result_root, args.run_id)
    aggregates = {}
    for table, dataset in TABLE_ORDER:
        path = os.path.join(run_dir, dataset, "aggregate.json")
        if os.path.isfile(path):
            aggregates[dataset] = load_json(path)
    if not aggregates:
        raise SystemExit(f"no aggregate.json under {run_dir}")

    lines = []
    lines.append(f"# CSPT2 复现结果（run_id `{args.run_id}`）\n")
    lines.append(f"- 生成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}")
    lines.append("- 代码：`/data2/lzj/lab/对比模型/CSPT2`（仅依据 CP-Transformer TGRS 2025 论文独立实现）")
    lines.append("- 数据划分：Mamba_test 主模型 `reference_protocol`（与 `common_hsi` 逐元素一致，单测校验）")
    lines.append("- 训练协议：13×13 / 500 epochs / dihedral8 / Adam(1e-4, 1e-6) / dropout 0.3 / batch=200（=eval batch）")
    lines.append("- 重复：每数据集 10 runs，随机划分种子逐 run 记录，模型 seed=49；整批统计、不挑 run")
    lines.append("- 评估顺序：固定 seed 打乱验证/测试样本顺序（避免 class-major 评估 batch 的 SSFA 伪影；见 README §4）")
    lines.append("- 指标：OA (%)、AA (%)、κ×100；mean ± population std\n")

    lines.append("## 1. 可直接进论文表 VIII–XI 的 CSPT 行数值\n")
    lines.append("| 表 | 数据集 | n | OA (%) | AA (%) | κ×100 |")
    lines.append("|---|---|---:|---|---|---|")
    for table, dataset in TABLE_ORDER:
        if dataset not in aggregates:
            lines.append(f"| {table} | {dataset} | - | MISSING | MISSING | MISSING |")
            continue
        a = aggregates[dataset]
        lines.append(
            f"| {table} | {dataset} | {a['n_runs']} | **{fmt(a['OA'])}** | "
            f"**{fmt(a['AA'])}** | **{fmt(a['Kappa'])}** |"
        )
    lines.append("")

    lines.append("## 2. 与论文现稿 CSPT 行 / 既有 CSPT 复现对比（OA / AA / κ×100）\n")
    lines.append("| 表 | 数据集 | CSPT2（本次独立复现） | 论文现稿 CSPT 行 | 既有 CSPT 修复版复现 |")
    lines.append("|---|---|---|---|---|")
    for table, dataset in TABLE_ORDER:
        if dataset not in aggregates:
            continue
        a = aggregates[dataset]
        paper = PAPER_CSPT_ROW.get(dataset, {})
        prior = PRIOR_CSPT_REPRO.get(dataset, {})

        def trio(source):
            if not source:
                return "-"
            return " / ".join(
                f"{source[m][0]:.2f}±{source[m][1]:.2f}" for m in ("OA", "AA", "Kappa")
            )

        lines.append(
            f"| {table} | {dataset} | {fmt(a['OA'])} / {fmt(a['AA'])} / {fmt(a['Kappa'])} | "
            f"{trio(paper)} | {trio(prior)} |"
        )
    lines.append("")

    lines.append("## 3. 逐 run 明细（OA / AA / κ×100）\n")
    for table, dataset in TABLE_ORDER:
        if dataset not in aggregates:
            continue
        a = aggregates[dataset]
        lines.append(f"### {dataset}（表 {table}，n={a['n_runs']}）\n")
        lines.append("| run | split_seed | selected_epoch | OA | AA | κ×100 |")
        lines.append("|---:|---|---:|---|---|---|")
        for run in a["runs"]:
            lines.append(
                f"| {run['run_index'] + 1} | {run['split_seed']} | {run['selected_epoch']} | "
                f"{run['OA']:.2f} | {run['AA']:.2f} | {run['Kappa']:.2f} |"
            )
        lines.append("")
        lines.append(
            f"- 协议：params={a.get('num_params')}, selection={a.get('selection_mode')}, "
            f"train/val/test={a.get('train_count')}/{a.get('val_count')}/{a.get('test_count')}\n"
        )

    lines.append("## 4. 使用与限制说明\n")
    lines.append("1. 本复现使用**干净划分**（train/val/test 互斥）；CP-Transformer 原论文 Table I 的 test 列疑似包含训练像素，其 ≈99% 与本表不可直接比较。")
    lines.append("2. CP-Transformer 官方代码未公开，本目录是 **paper-derived reproduction**；论文中应保留该限定。")
    lines.append("3. SSFA 按论文 Eq. (8) 在 batch 维做注意力（“b denotes the batch number”），因此指标依赖 eval batch *与排序*；本表固定 eval batch=200（=训练 batch），并把验证/测试样本顺序用固定 seed 打乱，使评估 batch 组成与训练一致（随机混合）。若改用 class-major 顺序（同类样本连续成批），诊断实测 LongKou 单 run 的 OA 可从 96.70 变为 98.1–98.4、个别类别（Cotton）出现 33.6%↔88.4% 的剧烈波动；因此该约定必须在论文表注/补充材料中写明。")
    lines.append("4. 数据划分为 Mamba_test 主模型同款 reference_protocol，每次 run 使用新的随机划分种子（已记录），与主模型及其他基线的划分策略一致。\n")

    output = args.output or os.path.join(HERE, f"RESULTS_{args.run_id}.md")
    with open(output, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
