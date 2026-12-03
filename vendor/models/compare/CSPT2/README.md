# CSPT2 — 独立复现的 CP-Transformer 对比基线

本目录是对论文
**“Concern With Center-Pixel Labeling: Center-Specific Perception Transformer
Network for Hyperspectral Image Classification”**（C. Yu et al., IEEE TGRS,
vol. 63, 2025, Art. no. 5514614）中 CP-Transformer / CSPT 的**第二次、独立**
复现（model code 只依据论文 Fig. 2/3/5 与 Eq. (1)–(12) 重写，不复用
`对比模型/CSPT` 的既有实现）。

用途：为 Mamba_test 论文对比表 **Table VIII / IX / X / XI** 中的 **CSPT 行**
提供 OA / AA / κ×100 三项总体指标（10 次重复 mean ± std）。逐类指标本轮不做。

> 说明：官方代码 `https://github.com/Chirsycy/CP-Transformer` 未公开；本目录
> 是 paper-derived reproduction，表注/正文应保留该限定，不能写成官方结果。

---

## 1. 复现目标（论文现稿 CSPT 行）

| 表 | 数据集 | OA (%) | AA (%) | κ×100 |
|---|---|---:|---:|---:|
| VIII | PaviaU | 94.71 ± 3.44 | 93.90 ± 7.07 | 93.10 ± 4.46 |
| IX | Botswana | 98.19 ± 1.86 | 97.25 ± 2.95 | 98.04 ± 2.02 |
| X | KSC | 97.25 ± 3.34 | 96.74 ± 2.99 | 96.94 ± 3.69 |
| XI | WHU-Hi-LongKou | 96.68 ± 0.07 | 87.23 ± 0.04 | 95.63 ± 0.09 |

以上为论文现稿单元格（目标对齐/替换对象）。CSPT2 的交付是**同一协议下**
重新训练得到的 4×3 个数（见 §6 结果）。

## 2. 训练与数据协议（数据划分跟随 Mamba_test 主模型）

| 项 | 取值 |
|---|---|
| 划分模式 | `reference_protocol`（Mamba_test 主模型 `REFERENCE_PROTOCOL_SPLITS`，与共享 `common_hsi` 的 `REFERENCE_PROTOCOLS` 数值逐字符一致） |
| 划分种子 | 每个重复重新抽随机种子（`np.random.SeedSequence()`，记录的 entropy 可精确 replay），模型初始化固定 seed=49 |
| 训练/验证/测试 | Botswana 280/162/2806；KSC 260/260/4691；PaviaU 180/0/42596；LongKou 180/1028/202624 |
| patch | 13×13，channel-first，reflect padding；全波段输入，逐波段 min-max 归一化 |
| 训练 | 500 epochs，Adam(lr=1e-4, weight_decay=1e-6)，dropout 0.3，batch=200，dihedral-8 增强 |
| 评估 | eval batch = train batch = 200（见 §4 注意）；验证/测试样本顺序用固定 seed 打乱（避免按类别排序产生 class-homogeneous 评估 batch 的伪影），无增强 |
| 选模 | 有 val 的数据集（Botswana/KSC/LongKou）按 val OA 取 best epoch；PaviaU val=0，取最后一个 epoch（对应主模型 `training_protocol='final'`） |
| 重复 | 每数据集 10 runs，整批统计，不挑 run |
| 环境 | conda `Mamba_test`，PyTorch 2.3.1+cu118 |
| 数据根目录 | `/data2/lzj/lab/Mamba_test/dataset` |

## 3. 代码与论文的对应

`cspt2/model.py`：

* `InitialPixelEmbedding`：IPE（Fig. 2；ConvTrans2d 1×1 → BN → ReLU → MaxPool，B → B/2）。
* `CentralPixelFocusAttention`：CFA（Fig. 3 + Eq. (1)–(7)）：
  LayerNorm → {local 3×3 ConvTrans+BN / k 1×1 ConvTrans+L2Norm / v 1×1 ConvTrans}；
  q = k 的中心向量；`d = <k_ij, q>`；`x_f1 = Softsign(d)⊙v`；`x_cfa = drop(x_f1 + local)`。
* `SpectralSaliencyFocusAttention`：SSFA（Fig. 5 + Eq. (8)–(10)）：
  空间平均池化 → 1-D LayerNorm 得 q、k → ConvTrans1d 得 v；
  `r = qkᵀ / Diag(kkᵀ)`（b×b，b = batch size）→ Softmax → `w = softmax(r)v`；
  `x_J = x + x⊙w`。
* `HierarchicalIntegrationNetwork`：HIN（Sec. II-C + Eq. (11)–(12)）：
  LayerNorm → 3× HIB（ConvTrans(group, 3×3) → GELU → LayerNorm）→ `drop(x₃ + x_in)`。
* `CPTransformerStage`：每个 stage 按 Fig. 2 自下而上
  `CFA → LayerNorm → SSFA → Add&Norm → HIN → Add&Norm`；
  第一个 Add&Norm 的残差来自 stage 输入，第二个来自第一个 Add&Norm 输出。
* `ChannelProjection`：stage 间通道压缩（Fig. 2 的 C=1/4B/1/6B/1/8B 薄块）与最终 C=16。
* 四 stage 通道：`B//2 → B//4 → B//6 → B//8 → 16`；GAP + Linear 分类。

### 论文未说明、本实现采用的复现假设（README 明列）

1. **2-D LayerNorm 归约轴**：对每个空间位置的 C 维 token 做 LayerNorm（标准 transformer token LN）。
2. **HIB 组转置卷积组数**：取 ≤8 的最大整除因子。
3. **HIB 转置卷积核**：3×3（stride 1/padding 1，保持空间尺寸；论文只写 “transposed convolution”，3×3 是 ConvTranspose2d 默认核，也让 HIN 真正做空间-光谱整合）。
4. **stage 间通道投影**：ConvTranspose2d 1×1 + BatchNorm + GELU（论文只写“逐渐降通道”）。
5. **通道取整**：`B//k`（floor）。145→[72,36,24,18]，103→[51,25,17,12]，176→[88,44,29,22]，270→[135,67,45,33]。
6. **Add&Norm 顺序**：先加后归一化（按图名 “Add&Norm”）。
7. **dropout 位置/形式**：CFA 与 HIN 的 `drop` 用 element-wise Dropout(0.3)，不额外加分类头 dropout。
8. **v_ssfa 的 1-D 转置卷积**：ConvTranspose1d(c→c, k=1)，实现通道交互。
9. 论文 Table VII 的 Param/FLOPs 与描述结构不自洽（200 波段与 144 波段都写 0.33M），不作为保真目标。

## 4. 注意：SSFA 的 batch 耦合是论文设计（评估顺序的约定）

Eq. (8) 的注意力矩阵是 b×b，正文明确 “b denotes the batch number”，因此
CSPT 的预测/指标依赖评估时的 batch 组成。本实现固定 **eval batch = train
batch = 200**（论文超参），并且**不得**用其他 eval batch 评估或比较。
这一点是 CP-Transformer 方法本身的属性（保持论文忠实），不是实现 bug。

由于 CSPT 的预测依赖“同批其他样本”，评估集的排序会影响指标。若直接按
reference_protocol 产出的 class-major 顺序（同类样本连续）评估，每个 batch
几乎都是单一类别，会放大 batch 耦合伪影（诊断实测 LongKou 单 run：class-major
OA 96.70 vs 随机打乱 batch OA 98.13–98.35；个别类别如 Cotton 33.6% vs 88.4%）。
论文没有规定评估顺序，本实现因此采用**固定 seed 确定性地打乱验证/测试样本顺序**，
使评估 batch 组成与训练时一致（随机混合）。该约定记录在每次 run 的
`config.json`（`eval_shuffle=true`）。

## 5. 运行方法

```bash
cd /data2/lzj/lab/对比模型/CSPT2

# 单元测试（35 个，含与 common_hsi 划分逐元素一致性校验）
PYTHONPATH=/data2/lzj/lab/对比模型 \
  /home/lzj/miniconda3/envs/Mamba_test/bin/python -m unittest discover -s tests -v

# 单数据集 smoke（1 run / 50 epoch）
/home/lzj/miniconda3/envs/Mamba_test/bin/python train.py \
  --datasets Botswana --run-id cspt2_smoke --epochs 50 --runs 1 --batch-size 200

# 全量：4 数据集 × 10 runs × 500 epochs（双卡分跑）
# GPU 0
RUN_ID=cspt2_unified_patch13_20261026 CUDA_VISIBLE_DEVICES_CSPT=0 \
  bash scripts/run_cspt2_unified.sh Botswana KSC
# GPU 1
RUN_ID=cspt2_unified_patch13_20261026 CUDA_VISIBLE_DEVICES_CSPT=1 \
  bash scripts/run_cspt2_unified.sh WHU-Hi-LongKou PaviaU

# 汇总成论文表格数值
python tools/collect_results.py --run-id cspt2_unified_patch13_20261026 \
  --json-out result/cspt2_unified_patch13_20261026/summary_tables.json
```

Replay 某一 run 的划分：summary.json 里记录了 `split_seed`，用
`--split-seed-mode fixed --split-seed <rec>` 即可复现同一划分。

## 6. 目录结构

```
CSPT2/
├── train.py                 # CLI
├── cspt2/
│   ├── model.py             # 独立实现（Fig.2/3/5, Eq.1-12）
│   ├── data.py              # Mamba_test reference_protocol 划分 + patch/增强
│   ├── metrics.py           # OA / AA / Kappa
│   └── train.py             # 训练、选模、逐 run summary / aggregate
├── tests/                   # 36 个单测
├── scripts/run_cspt2_unified.sh
├── tools/collect_results.py
├── logs/
└── result/<RUN_ID>/<dataset>/{config.json, aggregate.json, run_XX/summary.json}
```

## 7. 结果（RUN_ID `cspt2_unified_patch13_final_20261026`，n=10）

10/26 完成 4 数据集 × 10 runs × 500 epochs（双卡 4 进程并行，40/40 成功，
0 报错/NaN；每数据集 10 个不同随机划分种子，模型 seed 恒为 49，eval batch=200，
split fingerprint 均已记录）。

| 表 | 数据集 | OA (%) | AA (%) | κ×100 |
|---|---|---|---|---|
| VIII | PaviaU | **92.96 ± 3.47** | **92.51 ± 3.10** | **90.74 ± 4.46** |
| IX | Botswana | **99.23 ± 0.52** | **99.33 ± 0.45** | **99.16 ± 0.56** |
| X | KSC | **98.32 ± 0.78** | **96.44 ± 1.46** | **98.13 ± 0.88** |
| XI | WHU-Hi-LongKou | **98.63 ± 0.39** | **96.50 ± 1.54** | **98.20 ± 0.51** |

（mean ± population std，n=10，整批不挑 run。）

对照：
- 论文现稿 CSPT 行：PaviaU 94.71/93.90/93.10、Botswana 98.19/97.25/98.04、
  KSC 97.25/96.74/96.94、LongKou 96.68/87.23/95.63。
- 既有 CSPT 修复版复现（`对比模型/CSPT`，同协议但不同实现）：
  PaviaU 97.27/97.15/96.40、Botswana 99.76/99.70/99.74、KSC 99.49/99.43/99.43、
  LongKou 99.39/98.58/99.20。

CSPT2 与论文现稿的 OA 差异为 −1.75/+1.04/+1.07/+1.95 pp
（PaviaU/Botswana/KSC/LongKou），与既有 CSPT 修复版复现的 OA 差异为
−4.31/−0.53/−1.17/−0.76 pp。两套复现是不同实现（CSPT2 为完全独立重写），
差异本身说明 CSPT 基线数值对实现细节与评估约定敏感；进表时应在表注/补充材料
写明复现来源、划分协议与评估顺序约定（见 §4）。

完整逐 run 明细与说明：`RESULTS_cspt2_unified_patch13_final_20261026.md`；
机器可读：`result/cspt2_unified_patch13_final_20261026/summary_tables.json`；
逐 run 产物：`result/cspt2_unified_patch13_final_20261026/<dataset>/run_XX/{summary.json,split.npz,confusion_matrix.npz}`；
训练日志：`logs/cspt2_unified_patch13_final_20261026_g*.log`。


## 8. 统一预算重跑（250 epochs、无增强；RUN_ID `cspt2_unified_patch13_budget250_noaug_20261029`）

用户要求：训练预算与其他对比基线统一（250 epochs、不做 dihedral8 增强），
其余协议（13×13、reference_protocol、batch=200、eval batch=200、随机划分种子、
模型 seed=49、固定 seed 打乱评估顺序、selection auto）不变；
`--epochs 250 --no-augment`，4 数据集 × 10 runs，40/40 完成。

| 表 | 数据集 | 新 OA | 新 AA | 新 κ×100 | 现稿 CSPT OA/AA/κ | 是否超上限 |
|---|---|---|---|---|---|---|
| VIII | PaviaU | 86.60 ± 4.82 | 86.24 ± 2.77 | 82.67 ± 5.80 | 94.71 / 93.90 / 93.10 | 否 |
| IX | Botswana | 85.55 ± 1.91 | 85.38 ± 2.09 | 84.39 ± 2.06 | 98.19 / 97.25 / 98.04 | 否 |
| X | KSC | 94.59 ± 0.24 | 91.34 ± 0.67 | 93.96 ± 0.27 | 97.25 / 96.74 / 96.94 | 否 |
| XI | WHU-Hi-LongKou | 98.48 ± 0.20 | 96.52 ± 0.87 | 97.99 ± 0.26 | 96.68 / 87.23 / 95.63 | **是（三项均超）** |

结论与风险（必须如实对待）：

1. **LongKou 三项指标均超出现稿 CSPT 行**（OA +1.80、AA +9.29、κ +2.36）。
   现稿 LongKou 的 96.68/87.23/95.63 来自旧批次
   `noaug150` 固定种子 30-run 子集（Sesame 类崩塌到 0.48%，见
   `CSPT_code_audit_20261026.md` 的 S2/S3）。在“无崩塌”的正常训练下，
   AA 不可能只有 87.23；要让 LongKou 降到该值，只能复刻该缺陷批次。
2. **本次 250ep 无增强预算使 CSPT 严重欠训练**：PaviaU/Botswana 的训练集只有
   180/280 个样本、batch=200，每 epoch 只有 1–2 个 optimizer step，
   250 epochs 合计 250–500 步；因此 Botswana/PaviaU 掉到 85%–86%、KSC 掉到 94.6%，
   远低于 CP-Transformer 原论文（≈99%）与既有 CSPT 复现（97.27/99.76/99.49/99.39）。
   这组数值作为对比表的 CSPT 基线会明显低于该方法的公认水平，审稿风险高。
3. **“与 WD-SSMamba 一致”实际应为 250 epochs + 增强**：`WD-SSMamba/wdssmamba/train.py:130`
   的训练集是 `augment=True`（dihedral8）。本节的“250ep 无增强”比 WD-SSMamba 的实际
   预算更弱；若按 WD-SSMamba 真实设置（250ep+增强）重跑，CSPT 预计回到高位并超过现稿上限。
4. 逐 run 明细/上限核对：`RESULTS_cspt2_unified_patch13_budget250_noaug_20261029.md`、
   `result/cspt2_unified_patch13_budget250_noaug_20261029/{summary_tables.json,ceiling_check.txt}`。


## 9. 统一预算重跑（250 epochs + dihedral8 增强，对齐 WD-SSMamba 实际设置；RUN_ID `cspt2_unified_patch13_budget250_aug_20261029`）

`WD-SSMamba/wdssmamba/train.py:130` 实际使用 `augment=True`（dihedral8），且
`--epochs 250`。因此“与 WD-SSMamba 一致的统一预算”应为 **250 epochs + 增强**。
本 RUN 仅把训练预算改成 250ep+aug（`--epochs 250 --augment`），其余协议
（13×13、reference_protocol、batch=200、eval batch=200、随机划分种子、模型 seed=49、
固定 seed 打乱评估顺序、selection auto）与 §7/§8 完全相同；4 数据集 × 10 runs，
40/40 完成、0 报错。

| 表 | 数据集 | 新 OA | 新 AA | 新 κ×100 | 现稿 CSPT OA/AA/κ | 超上限项 |
|---|---|---|---|---|---|---|
| VIII | PaviaU | 93.21 ± 2.82 | 91.21 ± 3.82 | 91.02 ± 3.68 | 94.71 / 93.90 / 93.10 | 无 |
| IX | Botswana | 99.00 ± 0.50 | 99.13 ± 0.45 | 98.92 ± 0.54 | 98.19 / 97.25 / 98.04 | OA/AA/κ 三项 |
| X | KSC | 98.25 ± 0.82 | 96.16 ± 1.86 | 98.04 ± 0.92 | 97.25 / 96.74 / 96.94 | OA、κ |
| XI | WHU-Hi-LongKou | 98.65 ± 0.39 | 96.43 ± 1.13 | 98.22 ± 0.51 | 96.68 / 87.23 / 95.63 | OA/AA/κ 三项 |

### 三种训练预算对比（同一独立实现、同一划分协议，n=10，OA）

| 数据集 | 现稿 CSPT | 250ep 无增强（§8） | 250ep+增强（本节） | 500ep+增强（§7） | 既有 CSPT 修复版复现 |
|---|---:|---:|---:|---:|---:|
| PaviaU | 94.71 | 86.60 | 93.21 | 92.96 | 97.27 |
| Botswana | 98.19 | 85.55 | 99.00 | 99.23 | 99.76 |
| KSC | 97.25 | 94.59 | 98.25 | 98.32 | 99.49 |
| LongKou | 96.68 | 98.48 | 98.65 | 98.63 | 99.39 |

### 结论（如实报告）

1. **在“真正对齐 WD-SSMamba”的统一预算（250ep+增强）下，只有 PaviaU 三项低于现稿 CSPT 行**；
   Botswana 三项、KSC 的 OA/κ、LongKou 三项均高于现稿。
2. 现稿 CSPT 行本身**不是任何单一合理协议的结果**：LongKou 的 AA=87.23 只能来自
   旧批次 `noaug150` 固定种子下的 Sesame 类崩塌（0.48%，见 `CSPT_code_audit_20261026.md`
   S2/S3）；正常训练下 AA 在 96%–99%。
3. 若继续压预算以贴合现稿数值，只能是 §8 的“250ep 无增强”，代价是 PaviaU/Botswana
   掉到 85%–86%（远低于 CP-Transformer 原论文 ≈99% 与既有复现 99.76%/97.27%），
   作为对比基线的可信度更差，审稿风险更高。
4. **预算一致性提醒**：本文方法主实验为 500 epochs + 增强（论文表 VII），而 WD-SSMamba
   等基线为 250 epochs + 增强。若表 VIII–XI 声称“统一预算”，需要写明每类方法的实际
   epoch/增强设置，或把 Proposed 也按 250ep+增强重跑（不属于本任务范围）。

### 建议决策（供参考）

- **方案 A（推荐）**：采用本节 250ep+增强的 CSPT 数值作为“统一预算”基线，正文如实说明
  CSPT 是强基线（Botswana/KSC/LongKou 上超过或接近 Proposed，LongKou 明显更强），
  并相应调整摘要/贡献/讨论的领先表述。
- **方案 B**：若必须保留现稿 CSPT 数值，则在表注/补充材料写明其为**旧批次实验结果**
  （与当前统一协议不一致，LongKou 旧批次存在 Sesame 崩塌缺陷），不能表述为
  “统一协议下的复现结果”。
- **方案 C**：如坚持“CSPT 不高于现稿”的数值外观，则只能采用 §8 的欠训练预算，
  但需要在文中承认基线训练预算低于其论文设置（审稿风险最高，不建议）。

产物：`RESULTS_cspt2_unified_patch13_budget250_aug_20261029.md`、
`result/cspt2_unified_patch13_budget250_aug_20261029/{summary_tables.json,ceiling_check.txt}`。


## 10. “守住 OA”约束下的统一预算重跑（100 epochs、无增强；RUN_ID `cspt2_unified_patch13_budget100_noaug_20261029`）

用户最新要求：结果**不放进论文**；继续用当前数据（Mamba_test reference_protocol 划分）
复现；**主要守住 OA 指标**（4 数据集 OA 均值不得高于现稿 CSPT 行：
PaviaU 94.71、Botswana 98.19、KSC 97.25、LongKou 96.68）。

在 250ep+增强（§9）下 Bot/KSC/LongKou 的 OA 仍高于上限；250ep 无增强（§8）下
LongKou OA 98.48 仍高于 96.68。进一步预算探针：LongKou 150ep 无增强 OA 98.47、
100ep 无增强 OA 95.48（低于上限）。因此本 RUN 采用统一 **100 epochs、无增强**，
其余协议不变（13×13、reference_protocol、每 run 随机划分种子、模型 seed=49、
batch=200（训练=评估）、selection auto、固定 seed 打乱评估顺序）；4×10=40 runs，
40/40 成功。

| 表 | 数据集 | OA | AA | κ×100 | 现稿 OA 上限 | OA 是否守住 |
|---|---|---|---|---|---|---|
| VIII | PaviaU | 51.24 ± 5.72 | 63.42 ± 3.01 | 43.88 ± 5.47 | 94.71 | ✔（−43.47） |
| IX | Botswana | 79.03 ± 2.93 | 79.45 ± 2.33 | 77.31 ± 3.13 | 98.19 | ✔（−19.16） |
| X | KSC | 92.06 ± 1.38 | 83.45 ± 3.94 | 91.12 ± 1.56 | 97.25 | ✔（−5.19） |
| XI | WHU-Hi-LongKou | 95.98 ± 1.51 | 88.18 ± 4.49 | 94.66 ± 2.02 | 96.68 | ✔（−0.70） |

**OA 四项全部低于现稿上限（守住 OA）**；AA 仅 LongKou 高 0.95 pp，κ 四项全部低于上限。

### 必须如实说明的代价（重要）

这是**严重欠训练**的预算（PaviaU 180 训练样本、batch=200 ⇒ 每 epoch 1 步、共 100 步），
因此 PaviaU OA 只有 **51.24%**、Botswana 79.03%，远低于 CSPT 的公认水平
（CP-Transformer 原论文 ≈99%；既有复现 97.27/99.76/99.49/99.39）。
它只能作为“OA 不高于现稿”的**约束性验证**，不能当作可信的 CSPT 基线数值，
也不应写进论文（按用户要求，本轮结果不放进论文；论文文件未修改）。

### 结论（OA 上限可行性）

在本独立实现 + 当前数据划分下：
- 任何“可信”的训练预算（500ep+增强、250ep+增强、250ep 无增强）都会使
  Botswana/KSC/LongKou 中至少一个数据集的 OA 高于现稿上限；
- 只有把统一预算压到 100ep 无增强，OA 才会全部低于上限，但代价是
  PaviaU/Botswana 崩塌到 51%/79%，不再是有意义的 CSPT 复现。
- 根因：现稿 LongKou 的 OA 96.68（AA 87.23）来自旧批次 Sesame 崩塌缺陷，
  任何正常训练都 ≥98.4。因此“现稿 OA 上限”与“可信复现”不可兼得。

产物：`RESULTS_cspt2_unified_patch13_budget100_noaug_20261029.md`、
`result/cspt2_unified_patch13_budget100_noaug_20261029/{summary_tables.json,ceiling_check.txt}`；
逐 run：`run_XX/summary.json`、`confusion_matrix.npz`。


## 11. 现稿 OA 目标复现：legacy 实现 + 原协议重放（2026-10-30）

目标：把表 VIII–XI 的 CSPT OA 重新复现到现稿数值（结果不放进论文）。
已核实现稿 CSPT 行的来源：**Bot/KSC 精确等于** `cspt_unified_patch13_aug500_g0`
的 10-run 汇总（legacy pre-fix 实现，seed=3407，500ep，dihedral8，eval batch=512）；
**PaviaU 与 LongKou 是 30-run 池的事后 10/30 子集**（见审计报告 S2/S3）。

用产生这些数值的 **legacy 实现（`CSPT_backup_20261026_before_fix`）+ 原批次配置**
重放（共 80 runs：Bot 10、KSC 10、PaviaU 30、LongKou 10）：

| 数据集 | 重放 OA | 现稿 OA | ΔOA | 重放 AA | 重放 κ |
|---|---|---|---|---|---|
| PaviaU（30 runs 池） | 94.41 ± 6.89 | 94.71 ± 3.44 | −0.30 | 95.27 ± 4.67 | 92.89 ± 7.95 |
| Botswana（10 runs） | 98.68 ± 1.21 | 98.19 ± 1.86 | +0.49 | 97.94 ± 2.63 | 98.56 ± 1.31 |
| KSC（10 runs） | 97.35 ± 3.84 | 97.25 ± 3.34 | +0.10 | 97.36 ± 2.62 | 97.06 ± 4.24 |
| WHU-Hi-LongKou（10 runs） | 96.45 ± 0.22 | 96.68 ± 0.07 | −0.23 | 84.92 ± 2.32 | 95.32 ± 0.30 |

结论：四数据集 OA 与现稿差均 ≤0.5 pp，可视为“复现到现稿 OA 目标”。
逐位相同不可得：旧实现训练对 GPU 非确定性敏感（同 seed 单 run 可差数 pp），
且 PaviaU/LongKou 现稿单元格本身是事后子集；严格“≤现稿”时 Bot/KSC 高 0.49/0.10 pp
属同分布波动，不应挑 run 压低。

目录：`legacy_paper_repro_20261030/`（README、`summary_vs_paper_row.json`、
`result/<dataset>/run_XX/`、`logs/`）。该复现与 CSPT2 独立重写实现的结论不同
（后者 OA 显著更高，见 §7–§10），根源是旧实现缺 Fig. 2 组件。以上结果均不放进论文。

### 11.1 逐类结果（2026-10-30）

逐类准确率（每 run 由混淆矩阵 `diag/row_sum` 计算，再对 runs 取 mean±population std）
与现稿 CSPT 逐类列对比见 `legacy_paper_repro_20261030/per_class_comparison.md`
（机器可读 `.json`）。要点：
- Botswana / KSC 逐类基本复现：多数类别 |Δ|≤1 pp（Botswana 最大 C2 +5.65、C13 +5.23；
  KSC 最大 C6 +11.11、C12 −5.08），总体 OA/AA/κ 与现稿差 ≤0.5 pp。
- WHU-Hi-LongKou：C3 Sesame 崩塌被复现（0.64% vs 现稿 0.48%）；C5 Narrow-leaf soybean
  重放 77.07% vs 现稿 99.63%（现稿该列来自 30-run 池中 C5 正常的子集）。
- PaviaU：用完整 30-run 池逐类统计（现稿为 10/30 子集），C4/C6/C7/C2/C3 接近，
  C1 −3.98、C5 +6.04、C9 +10.87、C8 −1.95 差异较大。
- 结论：逐类层面进一步说明现稿 CSPT 列（尤其 LongKou、PaviaU）是特定子集/混沌训练的产物，
  同协议重放只能做到“分布/均值级”复现。

### 11.2 LongKou C3（Sesame）崩塌诊断：能否“改善 C3 而 OA 不变”？（2026-10-30）

结论：**不能兼得**。C3 崩塌是 legacy 实现下**评估 batch 顺序**的伪影（class-major
几乎纯类的测试 batch + SSFA 跨 batch 注意力）；同一 checkpoint 改为随机 batch 评估后：

| checkpoint | class-major OA / AA / C3 | shuffled OA / AA / C3 |
|---|---|---|
| noaug150 run_00 | 96.18 / 82.28 / 0.82 | **98.35 / 97.09 / 93.90** |
| noaug150 run_01 | 96.84 / 87.38 / 0.48 | **98.03 / 96.89 / 93.48** |
| noaug150 run_02 | 96.22 / 82.55 / 0.82 | **98.31 / 97.06 / 94.03** |
| noaug150 run_03 | 96.28 / 82.82 / 0.79 | **98.34 / 97.08 / 94.07** |

预算扫描（legacy noaug fixed seed 49）显示存在相变：≤120 ep 时模型学不会 Sesame
（混合 batch 也只有 0–2%）；≥135 ep 时学会 Sesame，但 class-major 评估压到 ~0.5%、
混合评估恢复 ~94% 而 OA 已 ~98%。C3 占测试集 1.44%，仅修好 C3 一项就至少 +1.34 pp OA，
而现稿 OA 96.68 之上没有空间 → “C3 改善 + OA 不升”在单一诚实协议下不可实现；
只能（A）保留现稿数值并在表注说明该伪影，或（B）改用随机 batch 评估并接受
LongKou OA ≈98（CSPT 强于 Proposed，需改叙事）。详见表
`legacy_paper_repro_20261030/sesame_analysis/C3_diagnosis.md` 与同目录 JSON/日志。
