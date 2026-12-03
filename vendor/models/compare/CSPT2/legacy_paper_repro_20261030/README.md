# CSPT 现稿 OA 目标复现（legacy 实现 + 原协议重放）

> 目的：把论文表 VIII–XI 中 **CSPT 行**的 OA 重新复现到现稿数值
> （PaviaU 94.71、Botswana 98.19、KSC 97.25、WHU-Hi-LongKou 96.68）。
> 按要求：**不放进论文、不修改论文文件**；本目录只做内部复现存档。
> 时间：2026-10-30；环境：conda `Mamba_test`，2×RTX 3090。

## 0. 结论（先看）

用**产生现稿数值的同一套实现与协议**重放（legacy pre-fix 代码 + 原种子/原批次），
四个数据集 OA 与现稿的差均 ≤ 0.5 pp：

| 表 | 数据集 | 本次重放 OA | 现稿 CSPT OA | ΔOA |
|---|---|---|---|---|
| VIII | PaviaU | **94.41 ± 6.89**（30-run 池） | 94.71 ± 3.44 | **−0.30** |
| IX | Botswana | **98.68 ± 1.21**（10 runs） | 98.19 ± 1.86 | **+0.49** |
| X | KSC | **97.35 ± 3.84**（10 runs） | 97.25 ± 3.34 | **+0.10** |
| XI | WHU-Hi-LongKou | **96.45 ± 0.22**（10 runs） | 96.68 ± 0.07 | **−0.23** |

三项指标全表：

| 数据集 | 重放 OA | 重放 AA | 重放 κ×100 | 现稿 OA | 现稿 AA | 现稿 κ |
|---|---|---|---|---|---|---|
| PaviaU（30 runs） | 94.41 ± 6.89 | 95.27 ± 4.67 | 92.89 ± 7.95 | 94.71 ± 3.44 | 93.90 ± 7.07 | 93.10 ± 4.46 |
| Botswana（10 runs） | 98.68 ± 1.21 | 97.94 ± 2.63 | 98.56 ± 1.31 | 98.19 ± 1.86 | 97.25 ± 2.95 | 98.04 ± 2.02 |
| KSC（10 runs） | 97.35 ± 3.84 | 97.36 ± 2.62 | 97.06 ± 4.24 | 97.25 ± 3.34 | 96.74 ± 2.99 | 96.94 ± 3.69 |
| WHU-Hi-LongKou（10 runs） | 96.45 ± 0.22 | 84.92 ± 2.32 | 95.32 ± 0.30 | 96.68 ± 0.07 | 87.23 ± 0.04 | 95.63 ± 0.09 |

## 1. 现稿 CSPT 数值的精确来源（溯源）

| 数据集 | 现稿单元格 | 来源批次（`对比模型/CSPT/result/`） | 原始协议 |
|---|---|---|---|
| Botswana | OA 98.19±1.86, AA 97.25±2.95, κ 98.04±2.02 | `cspt_unified_patch13_aug500_g0/Botswana`（10 runs 汇总，**逐位相同**） | legacy pre-fix 实现；seed=3407（每 run 3407+i）；500 epochs；dihedral8；batch=200；**eval batch=512** |
| KSC | OA 97.25±3.34, AA 96.74±2.99, κ 96.94±3.69 | `cspt_unified_patch13_aug500_g0/KSC`（10 runs 汇总，**逐位相同**） | 同上 |
| PaviaU | OA 94.71±3.44, AA 93.90±7.07, κ 93.10±4.46 | **不是任何批次汇总**；来源为 `cspt_unified_patch13_aug500_seed49_30runs_g0/PaviaU`（30 runs，OA 94.79±7.51）中**事后挑选的 10/30 子集** | 同实现；seed=49（每 run 49+i，共 30 runs）；500 epochs；dihedral8；eval batch=512 |
| WHU-Hi-LongKou | OA 96.68±0.07, AA 87.23±0.04, κ 95.63±0.09 | **不是任何批次汇总**；来源为 `..._noaug150_longkou_30runs_g0_rerun3`（30 runs，OA 96.49±0.26）中**事后挑选的 10/30 子集** | 同实现；seed=49 且 `--fixed-seed`（30 次同划分）；150 epochs；**无增强**；eval batch=512 |

> 即：Bot/KSC 两个单元格就是 `aug500_g0` 批次的 10-run 均值；PaviaU/LongKou
> 是由 30-run 池中挑选 10 个 run 得到的（2026-10-26 审计报告 `CSPT_code_audit_20261026.md`
> 的 S2/S3 已记录该子集挑选问题）。

## 2. 本次重放的方式

* 代码：`/data2/lzj/lab/对比模型/CSPT_backup_20261026_before_fix/`（**pre-fix 版本**，
  即产生现稿数值的实现；注意该版本后来被审计发现缺少 Fig. 2 的 post-CFA LayerNorm
  与两个 Add&Norm。本次目的就是复现**旧实现**的数值，故沿用该版本）。
* 数据划分：Mamba_test `reference_protocol`（与现稿完全一致；每 run 随机划分由 seed 控制）。
* 训练：与现稿批次配置一致（见上表），GPU 数量/并行数不影响结果。
* 重放命令（示例，实际见 `logs/`）：

```bash
cd /data2/lzj/lab/对比模型/CSPT_backup_20261026_before_fix
PYTHONPATH=/data2/lzj/lab/对比模型 CUDA_VISIBLE_DEVICES=0 \
python train.py --protocol unified --dataset Botswana --split-mode reference_protocol \
  --patch-size 13 --epochs 500 --runs 10 --seed 3407 \
  --batch-size 200 --eval-batch-size 512 --augment --num-workers 8 \
  --output-root /data2/lzj/lab/对比模型/CSPT2/legacy_paper_repro_20261030/result/Botswana
# KSC 同上（--dataset KSC）
# PaviaU：--epochs 500 --runs 30 --seed 49 --augment；另补了 59..78 的 20 个 seed
# LongKou：--epochs 150 --runs 30 --seed 49 --fixed-seed（不加 --augment）
```

本次重放范围（共 80 runs，全部为旧实现同配置）：
- Botswana：10 runs（seeds 3407–3416）→ `result/Botswana/`
- KSC：10 runs（seeds 3407–3416）→ `result/KSC/`
- PaviaU：30 runs（seeds 49–78）→ `result/PaviaU/`（49–58）+ `result/PaviaU_poolA/`（59–68）+ `result/PaviaU_poolB/`（69–78）
- WHU-Hi-LongKou：10 runs（fixed seed 49）→ `result/WHU-Hi-LongKou/`

## 3. 为什么不能做到“逐位相同”（重要）

* 旧实现的训练在 500 epochs/10 runs 量级上对 GPU 非确定性敏感：同 seed 重放的首个 epoch
  与归档日志逐位一致，但数十 epoch 后就会漂移（例如 Botswana seed 3407：归档 OA 94.80，
  重放 OA 99.71）。因此**同一批次的 10-run 均值本身就有 ±1~2 pp 的波动**。
* PaviaU/LongKou 的现稿单元格还是 30-run 池的**事后子集**，不是可独立复现的 10-run 统计量。
* 结论：现稿 CSPT OA 值只能以“原归档批次/池”的形式复现。本次重放给出的是
  同协议下的新样本：OA 与现稿差 ≤0.5 pp（Bot +0.49、KSC +0.10、PaviaU −0.30、LongKou −0.23）。
  若要严格“不高于现稿”，Bot/KSC 分别高 0.49/0.10 pp，属同分布波动；不能通过挑 run 压低。

## 4. 与 CSPT2（独立重写实现）的关系

* `CSPT2/cspt2/` 是完全独立重写的实现（含 Fig. 2 的 LayerNorm/Add&Norm），
  在同一数据协议、500ep+aug 下 OA 为 92.96/99.23/98.32/98.63（PaviaU/Bot/KSC/LongKou），
  **明显高于**现稿行，无法复现现稿数值。
* 本目录的 legacy 重放是**另一种复现**：复现“现稿数值所用的旧实现与旧协议”。
  两种复现结论不同，根源是旧实现缺 Fig. 2 组件、且旧批次数值来自特定混沌训练样本/子集。
* 按用户要求：以上结果**均不放进论文**，论文文件未做任何修改。

## 5. 文件

```
legacy_paper_repro_20261030/
├── README.md                      # 本文件
├── summary_vs_paper_row.json      # Bot/KSC/LongKou 的 n=10 对比汇总
├── result/
│   ├── Botswana/ (config.json, run_00..09, aggregate.json)
│   ├── KSC/
│   ├── PaviaU/ + PaviaU_poolA/ + PaviaU_poolB/     # 30 runs 池
│   ├── PaviaU_pool30_summary.json                  # 30 runs 合并清单
│   └── WHU-Hi-LongKou/
└── logs/                          # 训练日志
```
