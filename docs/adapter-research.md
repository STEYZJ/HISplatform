# 外部对比模型适配调研

调研日期：2026-12-03  
调研范围：`../lab/对比模型` 下所有可训练模型仓库；不修改任何外部仓库，仅阅读入口/解析器/结果写出代码。按要求排除 `CSPT_backup_*`、`ccfs-python`、`common_hsi`（后者仅作为共享数据层被引用）。  
说明：下文路径均以 `COMP=../lab/对比模型` 为根；行号对应当前本地版本。  
方法：targeted grep/read + `--help`（仅快速、只读导入验证）。未运行训练。

---

## 1. 结论速览

- 13 个 PyTorch 入口在 `Mamba_test` 环境下 `--help` 全部通过，包括 `WD-SSMamba`（硬依赖 `mamba_ssm`）和 `Mamba-in-Mamba`（vendored `timm`）。
- `IEEE_TGRS_GCN` 的统一入口 `train_unified_gcn.py` 实际是 **TensorFlow 1.x 兼容模式**（`tensorflow.compat.v1`），不能放进上述 PyTorch 环境；本机可用 `$HOME/lab/.venvs/compare_tf`（TF 2.13.1，`compat.v1`）跑通 `--help`。
- 指标 scale 不统一：0–1 的是 `DGFNet`、`SSEFN`、`DBMGNet`、`SpectralFormer`、`SS_Mamba`；0–100 的是 `CSPT/CSPT2`、`WD-SSMamba`、`NoCode`、`HGTFN`、`SCMT`、`CSCANet`、`IEEE_TGRS_GCN`。`Mamba-in-Mamba` 最特殊：Accuracy 0–100，Kappa/F1 0–1，且没有 AA。
- 没有结构化 summary JSON 的仓库：`SSEFN`、`CSCANet`、`DBMGNet`、`SpectralFormer`、`SS_Mamba`、`Mamba-in-Mamba`。其中 `CSCANet`/`SpectralFormer`/`SS_Mamba` 只能解析文本或 PNG 文件名。
- 没有 checkpoint 的仓库：`CSPT2`、`SCMT`、`SpectralFormer`、`SS_Mamba`。平台无法做“从 checkpoint 重新推理”。
- 没有分类图能力的仓库：`CSPT`、`CSPT2`、`NoCode_Reproductions`、`DBMGNet`（训练模式）/ `IEEE_TGRS_GCN`（需显式 flag）。
- 推荐环境：`Mamba_test`（Python 3.8.20，torch 2.3.1+cu118，mamba_ssm 2.2.2）。`HIS_test` 缺 `mamba_ssm`；`DeepShake` 缺 sklearn/matplotlib/skimage；`FISH` 没有科学计算栈。GCN 单独用 `$HOME/lab/.venvs/compare_tf`。

---

## 2. 参数矩阵

### 2.1 入口、数据集、数据根、输出根、seed/runs

| 仓库 | 规范入口 | 支持数据集（解析器/文档） | data root | output root 及布局 | seed / runs |
|---|---|---|---|---|---|
| CSPT | `COMP/CSPT/train.py` | `--protocol unified`：Botswana/PaviaU/KSC/WHU-Hi-LongKou；`--protocol paper`：Indian_pines/Houston/KSC/Botswana | `--data-root`（默认 `../lab/Mamba_test/dataset`） | `--output-root`；`<out>/run_XX_split_<split_seed>_model_<model_seed>/` | `--seed`（模型 seed）、`--model-seed`、`--split-seed-mode {random,seed,fixed}`、`--split-seed`、`--fixed-seed`；`--runs N` |
| CSPT2 | `COMP/CSPT2/train.py` | `--datasets` 逗号列表，仅 Botswana/PaviaU/KSC/WHU-Hi-LongKou | `--data-root` | `--result-root`；`<out>/<run-id>/<dataset>/run_XX/`；全局 `<out>/<run-id>/summary_all_datasets.json` | 只有 `--model-seed`（没有 `--seed`）；`--split-seed-mode`/`--split-seed`；`--runs N`；`--start-run` |
| WD-SSMamba | `COMP/WD-SSMamba/train.py`（转调 `wdssmamba/train.py`） | argparse choices：Botswana、Houston、KSC、PaviaU、WHU-Hi-HongHu、WHU-Hi-LongKou；unified split 仅统一 4 数据集 | `--data-root` | `--output-root`；`<out>/<dataset>_<split>/run_XX_seed_<seed>/` | `--seed`；`--runs N` |
| NoCode_Reproductions | `COMP/NoCode_Reproductions/train.py` | 4 个统一数据集；`--model {mscdm,bissformer,s2dbft,miefsl,plgcn,dbhgcn}` | `--data-root` | `--output-root`；`<out>/<model>_<dataset>_seed<seed>/` | `--seed`；无 `--runs`（每次一 seed） |
| DGFNet | `COMP/DGFNet/train_hsi_dgfnet.py` | 4 个统一数据集（choices） | `--data-root` | `--output-root`；`<out>/<dataset>/patch_<p>_<splitmode>_train_<count>/<timestamp>/` | `--seed`；无 `--runs` |
| SSEFN | `COMP/SSEFN/train.py` | 4 个统一数据集（choices） | `--data-root` | `--output-root`（默认 `./work_dir/<save_folder_name>`）；固定追加 `SSEFN/run/` | `--seed`；无 `--runs` |
| HGTFN | `COMP/HGTFN/main.py` | 4 个统一数据集（choices） | `--data-root` | `--output-root`；结果直接写根，checkpoint 在 `<out>/model/` | `--seed`、`--seed-list`、`--runs N` |
| SCMT | `COMP/SCMT/src/workflow.py` | `--dataset` choices 仅 4 个统一数据集 | `--data-root` | `--output-root`；JSON 为 `<out>/<uniq_name>_test_<timestamp>.json`（不传 `--config` 时默认 3 个 config，每次调用产生 3 份），map 为 `<out>/<uniq_name>/` | `--seed`；无 `--runs` |
| CSCANet-main | `COMP/CSCANet-main/model/train.py` | 7 个：Botswana、KSC、WHU-Hi-HanChuan、WHU-Hi-HongHu、WHU-Hi-LongKou、PaviaU、Houston（别名见 `DATASET_ALIASES`） | **无 `--data-root`**；仅 `HSI_DATA_ROOT` 环境变量 + 仓库内 `model/data` 回退 | `--output-root`；固定子目录 `cla_pth/`、`report/`、`classification_maps/` | `--seed`；`--iterations N` 等价 runs，**默认 10** |
| DBMGNet | `COMP/DBMGNet/demo_DBMGNet.py` | unified 4 个；另有 legacy Indian/Pavia/Houston/Trento/LK/Aug/Bot | `--data-root` | `--output-root`；权重/map 在 `<out>/<dataset>/`；日志固定 `<cwd>/logs/DBMGNet.log` | `--seed`；无 `--runs` |
| IEEE_TGRS_SpectralFormer | `COMP/IEEE_TGRS_SpectralFormer/demo.py` | 4 个统一数据集（`DATASET_ALIASES`） | `--data-root` | `--output-root`；结果直接写根 | `--seed`；无 `--runs` |
| SS_Mamba | `COMP/SS_Mamba/main.py` | 别名：Botswana、IndianPines、Pavia、PaviaU、Houston、HoustonU、KSC、WHU-Hi-LongKou | `--data_dir`（下划线） | `--output-root`；结果直接写根 | `--seed`；`--runs N` |
| Mamba-in-Mamba | `COMP/Mamba-in-Mamba/main.py` | `--dataset` choices：PaviaC、Salinas、PaviaU、KSC、IndianPines、Botswana、Houston2018、Houston2013、WHU-Hi-LongKou | `--folder` | `--output_root`（下划线）；checkpoint 在 `<out>/<snake_model>/<dataset>/` | `--seed`；`--runs N` |
| IEEE_TGRS_GCN | `COMP/IEEE_TGRS_GCN/train_unified_gcn.py` | 4 个统一数据集（choices） | `--data-root` | `--output-root`；`<out>/run_XX_seed_<seed>/` | `--seed`；`--runs N` |

### 2.2 训练超参 flag

| 仓库 | epochs | batch | lr | patch | device / GPU | prediction map |
|---|---|---|---|---|---|---|
| CSPT | `--epochs` | `--batch-size`、`--eval-batch-size` | `--lr` | `--patch-size` | `--device {cuda,cpu}` | **无** |
| CSPT2 | `--epochs` | `--batch-size`、`--eval-batch-size`（必须等于 batch） | `--lr` | `--patch-size` | `--device`（字符串，默认 `auto`） | **无** |
| WD-SSMamba | `--epochs` | `--batch-size`、`--eval-batch-size` | `--lr` | `--patch-size` | `--device` 仅接受 `cuda`（`cuda` 以外直接 raise） | `--save-prediction-map` |
| NoCode | `--epochs` | `--batch-size`、`--eval-batch-size` | `--lr` | `--patch-size` | `--device` | **无** |
| DGFNet | `--epochs` | `--batch-size`、`--eval-batch-size` | `--lr` | `--patch-size`，**强制 13** | `--gpu <int>`（无 `--device`） | `--save-prediction-map` |
| SSEFN | `--EPOCHS`（大写） | `--batch_size` | `--learning_rate`（无 `--lr`） | `--patch-size` | **无 flag**，硬编码 `cuda:0` | `--save-prediction-map` |
| HGTFN | `--epochs` | **无**（全图/图节点） | `--learning-rate`（连字符） | `--patch-size` 仅记录、不参与图构建 | **无 flag**，硬编码 `cuda:0` | 默认写图；`--no-save-map` 关闭 |
| SCMT | `--epochs` | **无 CLI**，仅 config `data.batch_size` | **无 CLI**，仅 config `train.lr` | `--patch-size` | **无 flag**；`SCMT_DEVICE` 环境变量 | `--save-prediction-map` |
| CSCANet | `--epochs` | `--batch-size` | **无 CLI**，硬编码 `5e-4` | `--patch-size` | **无 flag**，硬编码 `cuda:0` | 默认每 iteration 写图，无法关闭 |
| DBMGNet | `--epoches`（拼写如此） | `--batch_size` | `--learning_rate` | `--patches` / `--patch-size` | `--gpu_id`（字符串）；模型硬编码 `.cuda()` | 仅 `--flag_test test` 时写 `mamba.png` |
| SpectralFormer | `--epoches` | `--batch_size` | `--learning_rate` | `--patches` / `--patch-size` | `--gpu_id`；模型硬编码 `.cuda()` | `--save-prediction-map` |
| SS_Mamba | `--epoch` | `--batch_size` | `--lr` | `--windowsize` | **无 flag**，自动 cuda | 默认写 PNG，无法关闭 |
| Mamba-in-Mamba | `--epoch` | `--batch_size` | `--lr`（不传则模型默认） | `--patch_size` | `--cuda <int>`（-1=CPU） | `--save-prediction-map` |
| IEEE_TGRS_GCN | `--epochs` | `--batch-size`、`--eval-batch-size` | `--learning-rate` | `--patch-size` 仅协议占位、不参与模型 | `--device {cuda,cpu}` | `--save-prediction-map` |

### 2.3 结果、scale、逐类/混淆矩阵/best epoch、产物 glob

| 仓库 | OA/AA/Kappa 文件 | scale | 逐类 / CM / best epoch | checkpoint glob | 分类图 / 标签 glob |
|---|---|---|---|---|---|
| CSPT | `<out>/run_*/summary.json` 的 `metrics.{oa,aa,kappa}`；`<out>/aggregate.json` 汇总 | **0–100** | 逐类 `metrics.per_class_accuracy`；CM `metrics.confusion_matrix`；`best_epoch` 有 | `<out>/run_*/best.pt` | 无 |
| CSPT2 | `<result-root>/<run-id>/<dataset>/run_XX/summary.json`（`OA`/`AA`/`Kappa` 大写）；`aggregate.json`；`summary_all_datasets.json` | **0–100** | 逐类/CM 只在 `run_XX/confusion_matrix.npz`；best epoch 字段 `selected_epoch` | **无 checkpoint** | 无 |
| WD-SSMamba | `<out>/<dataset>_<split>/run_XX_seed_*/summary.json` 的 `metrics.*`；`aggregate.json` | **0–100** | 逐类 `metrics.per_class_accuracy`；CM `metrics.confusion_matrix`；`best_epoch` 有 | `<out>/<dataset>_<split>/run_*/best.pt` | `<run>/prediction_labels.npy`、`prediction_color.png`、`prediction_metadata.json` |
| NoCode | `<out>/<model>_<dataset>_seed*/metrics.json` | **0–100** | 逐类 `per_class_accuracy`；CM `confusion_matrix`；`best_epoch` 在 metrics 内 | `<out>/<model>_<dataset>_seed*/model.pt` | 无 |
| DGFNet | `<out>/<dataset>/<split_tag>/<ts>/summary.json` 的 `test_metrics.*` | **0–1** | 逐类 `test_metrics.per_class_accuracy`；CM `test_metrics.confusion_matrix`；`best_epoch`、逐 epoch `history` 有 | `<...>/best_model.pt` | `<...>/prediction_labels.npy` 等（同 CSPT 命名） |
| SSEFN | `<out>/SSEFN/run/result.txt`（文本 `OA=`/`AA=`/`kpp=`） | **0–1** | `acc per class:` 文本；CM 无；best epoch 未写 | `<out>/SSEFN/run/best.pth`（按 val loss，单文件覆盖） | `<out>/SSEFN/run/prediction_labels.npy` 等 |
| HGTFN | `<out>/summary.json` 与 `metrics.json` 的 `test_metrics.*` | **0–100** | 逐类 `per_class_accuracy`；**无 CM**；**无 best epoch**；无逐 epoch JSON | `<out>/model/best_model.pt`（多 seed 覆盖） | `<out>/HGCN-MHF_<dataset>_<train_num>_<oa_fraction>.png`；`<out>/<dataset>_Seg_<scale>.png` |
| SCMT | `<out>/<uniq_name>_test_<timestamp>.json` 的 `eval.{oa,aa,kappa}` | **0–100** | 逐类 `eval.each_acc`；CM 为 `eval.confusion` 字符串；**无 best epoch**；`epoch_loss` 有 | **无 checkpoint** | `<out>/<uniq_name>/prediction_labels.npy`、`prediction_color.png`、`prediction_metadata.json` |
| CSCANet | `<out>/report/CSCANet_<run_tag>.txt`（文本 `OAs/AAs/KAPPAs for each iteration`） | **0–100** | 文本 classification report；CM 无独立文件；`Best Epoch` 有 | `<out>/cla_pth/<run_tag>/<run_tag>_<iter>.pth` | `<out>/classification_maps/<run_tag>_predictions_<iter>.png/.eps`、`<run_tag>_gt.png` |
| DBMGNet | `<cwd>/logs/DBMGNet.log` 与 stdout：`BestEpoch: ... OA: ... / AA: ... / Kappa: ...` | **0–1** | 逐类在 `All_Accuracy:` 行（数组）；CM 无；best epoch 在日志 | `<out>/<dataset>/bs<batch>_lr<lr>_epoch<ep>_testF<tf>_patch<p>.pth` | 仅 test 模式 `<out>/<dataset>/mamba.png` |
| SpectralFormer | `<out>/summary.txt`：`OA: ... / AA: ... / Kappa: ...` + 逐类数组 | **0–1** | 逐类第二行数组；CM 无；**无 best epoch**；无 history | **无 checkpoint** | `<out>/prediction_labels.npy` 等 |
| SS_Mamba | `<out>/<net>_<date>_<dataset>_..._end.txt`；`<out>/..._lr_..._.npy` | **0–1** | 文本 `Mean of all elements accuracy` 与 `Mean of confusion matrix`；**无 best epoch** | **无 checkpoint** | `<out>/<dataset>_<date>_<num>_OA_<oa>_<model>.png`（PNG only） |
| Mamba-in-Mamba | **无 summary 文件**；stdout `Accuracy`/`Kappa`/`F1 scores`；`--skip_full_inference` 且未开 map 时 `<out>/pilot_summary.txt` | Accuracy **0–100**，Kappa/F1 **0–1**，**无 AA** | 逐类 F1 只在 stdout；CM 只在 stdout/visdom；无 best epoch（checkpoint 文件名含 epoch） | `<out>/<snake_model>/<dataset>/<timestamp>_epoch<E>_<metric>.pth`（每 `max(1, epoch//20)` epoch 存一个） | `<out>/prediction_labels.npy` 等（flag 开启时） |
| IEEE_TGRS_GCN | `<out>/run_XX_seed_*/run_summary.json`、`metrics.json`；根 `<out>/summary.json` | **0–100** | 逐类 `test_metrics.per_class_accuracy`；CM `confusion_matrix`；`best_epoch`、`history` 有 | `<out>/run_XX_seed_*/model.ckpt*`（TF 多文件） | `<run>/prediction_labels.npy` 等 |

---

## 3. 环境兼容性

已用四个 conda 环境的解释器做 `importlib.util.find_spec` 探测，仅探测、不安装：

| 包 | Mamba_test | HIS_test | DeepShake | FISH |
|---|---|---|---|---|
| Python | 3.8.20 | 3.10.20 | 3.10.22 | 3.11.15 |
| torch | 2.3.1+cu118 | 2.3.1+cu118 | 2.11.0+cu128 | 无 |
| mamba_ssm | 2.2.2（可 import） | 无 | 2.3.2.post1 | 无 |
| timm | 无 | 无 | 无 | 无 |
| einops | 0.8.1 | 0.8.0 | 0.8.2 | 无 |
| sklearn | 有 | 有 | **无** | 无 |
| scipy/numpy | 有 | 有 | 有 | 无 |
| matplotlib | 有 | 有 | **无** | 无 |
| skimage | 有 | 有 | **无** | 无 |
| seaborn | 有 | **无** | **无** | 无 |
| yaml | 有 | **无** | 有 | 有 |
| h5py | 有 | 有 | **无** | 无 |
| tensorflow | 无 | 无 | 无 | 无 |

结论：

- **首选 `Mamba_test`**。13 个 PyTorch 入口的 `--help` 均在该环境通过；它与现有 `scripts/run_unified_benchmark.sh` 的实际选择一致（除 GCN）。注意 `CSCANet`/`DGFNet`/`SCMT` 的 README/environment.yml 推荐 Python 3.10，`Mamba_test` 是 3.8；目前只验证了导入与 `--help`，真实训练仍需 smoke 确认。
- `SS_Mamba` 的 `timm` import 有 try/except 回退，因此 `Mamba_test` 缺 `timm` 不阻塞；`Mamba-in-Mamba` 仓库内自带 `timm/`，以仓库为 cwd 时可正常 import。
- `HIS_test` 缺 `mamba_ssm`，无法跑 `WD-SSMamba`/`SS_Mamba` 的 Mamba 路径；且缺 seaborn/yaml/pandas。
- `DeepShake` 虽有 `mamba_ssm`，但缺 sklearn/matplotlib/skimage/seaborn/joblib/h5py，几乎全部对比模型不可用。
- `FISH` 没有 torch/numpy/scipy，不可用。
- `IEEE_TGRS_GCN` 四个 conda 环境都不满足；本机 `$HOME/lab/.venvs/compare_tf/bin/python`（TensorFlow 2.13.1，`compat.v1`）可 `--help`。它不是 conda env。

---

## 4. 逐仓库笔记

### 4.1 CSPT

- 入口：`COMP/CSPT/train.py`；解析器 `build_parser()` 在 `train.py:342-401`。
- 关键 flag：`--protocol unified|paper`、`--dataset`、`--data-root`、`--output-root`、`--device {cuda,cpu}`、`--runs`、`--seed`、`--model-seed`、`--split-seed-mode {random,seed,fixed}`、`--split-seed`、`--selection-mode {auto,val,final}`、`--epochs`、`--batch-size`、`--eval-batch-size`、`--lr`、`--weight-decay`、`--dropout`、`--patch-size`、`--split-mode`、`--train-count-per-class`、`--sample-size`、`--val-ratio`、`--augment`、`--amp`、`--save-split`、`--max-*-samples`。
- 模型参数：`CPTransformer(in_channels, num_classes, dropout)`（`cspt/model.py:179-185`），深度固定 4 stage；除 dropout 外无模型结构 CLI。
- 输出：`<output-root>/run_XX_split_<split_seed>_model_<model_seed>/summary.json`（`train.py:196, 259-285`），`best.pt`（`train.py:254`），`aggregate.json`（`train.py:303-333`）。
- 指标：summary.metrics 为 0–100；逐类/CM 都有；`best_epoch` 有。
- 缺口：**无分类图/标签导出**；无逐 epoch 结构化 history（仅 stdout）；`--split-seed-mode random` 时 run 目录名不可预测，需 glob。

### 4.2 CSPT2

- 入口：`COMP/CSPT2/train.py`；解析器 `train.py:48-93`。
- 关键 flag：`--datasets`（**复数、逗号分隔、必填**）、`--data-root`、`--result-root`、`--run-id`、`--patch-size`、`--epochs`、`--runs`、`--batch-size`、`--eval-batch-size`、`--lr`、`--weight-decay`、`--dropout`、`--num-workers`、`--model-seed`、`--split-seed-mode {random,fixed}`、`--split-seed`、`--selection-mode {auto,val,final}`、`--num-stages`、`--num-hibs`、`--device`、`--normalize`、`--start-run`、`--overwrite`、`--save-split`、`--augment/--no-augment`。
- 约束：`--eval-batch-size` 必须等于 `--batch-size`，否则直接退出（SSFA 跨 batch attention，`train.py:97-106`）。
- 输出：`<result-root>/<run-id>/<dataset>/run_XX/summary.json`（`cspt2/train.py:320-366`），`confusion_matrix.npz`（含 CM/逐类/support，`cspt2/train.py:367-373`），`aggregate.json`（同目录），`summary_all_datasets.json`（`train.py:162-165`）。
- 指标：`OA`/`AA`/`Kappa` 大写，0–100；逐类/CM 在 npz；`selected_epoch` 即 best epoch。
- 缺口：**无 checkpoint**（全仓无 `torch.save`）；**无分类图**；JSON 无逐类数组（需读 npz）。

### 4.3 WD-SSMamba

- 入口：`COMP/WD-SSMamba/train.py`（一行转调 `wdssmamba.train.main`）；真实解析器在 `wdssmamba/train.py:405-443`。
- 关键 flag：`--dataset`、`--split`（注意不是 `--split-mode`）、`--data-root`、`--output-root`、`--device {cuda,cpu}`、`--runs`、`--seed`、`--epochs`、`--patch-size`、`--batch-size`、`--eval-batch-size`、`--lr`、`--weight-decay`、`--dropout`、`--hidden-channels`、`--embed-dim`、`--num-blocks`、`--d-state`、`--d-conv`、`--expand`、`--save-prediction-map`。
- 模型参数约束：`--embed-dim == --hidden-channels * 2`（`train.py:451-453`）；默认 `hidden=32, embed=64`。
- 输出：`<out>/<dataset>_<split>/run_XX_seed_<seed>/summary.json`（`train.py:232, 317-338`）、`best.pt`（`train.py:273`）、`aggregate.json`（`train.py:353-393`）。
- 指标：0–100；逐类/CM/best_epoch 均有。
- 缺口/blocker：`--device` 非 `cuda` 直接 RuntimeError（`train.py:461-462`）；硬 import `mamba_ssm`（`wdssmamba/model.py:6`）；分类图需 `--save-prediction-map`，写 `prediction_labels.npy`/`prediction_color.png`/`prediction_metadata.json`（`train.py:278-303`）。

### 4.4 NoCode_Reproductions（6 个模型）

- 入口：`COMP/NoCode_Reproductions/train.py`；解析器 `parse_args()` 在 `train.py:284-347`。
- 模型：`mscdm`、`bissformer`、`s2dbft`、`miefsl`、`plgcn`、`dbhgcn`，共用同一入口与参数。
- 关键 flag：`--model`、`--dataset`、`--data-root`、`--output-root`、`--device`、`--seed`、`--epochs`、`--batch-size`、`--eval-batch-size`、`--num-workers`、`--lr`、`--weight-decay`、`--patch-size`、`--pca-components`、`--augment`、`--amp`、`--split-mode`、`--train-count-per-class`、`--sample-size`、`--val-ratio`、`--max-*-samples`。
- 模型参数：`--feature-dim`、`--metric-dim`、`--hidden-dim`、`--embed-dim`、`--dropout`、`--heads`、`--groups`、`--partition-size`、`--mscdm-mode {1d,2d,3d}`、`--metric-loss-weight`、`--metric-margin`、`--dpp-lambda`、`--metric-norm-mu`、`--mie-weight`、`--mie-mask-ratio`、`--semantic-npy`、`--superpixels`、`--k-neighbors`、`--hops`、`--dbhgcn-pca-dim`、`--ssrfm-paths`、`--aux-loss-weight`。
- 输出：`<out>/<model>_<dataset>_seed<seed>/metrics.json`、`config.json`、`model.pt`（`train.py:272-281`）。
- 指标：0–100；逐类/CM/best_epoch 都在 `metrics.json`（`repro_hsic/metrics.py:14-46`）。
- 缺口：**无分类图**；无 `--runs`（平台需多次调用换 seed）；无逐 epoch history；`dbhgcn` 依赖 skimage SLIC + sklearn PCA，相对最重。

### 4.5 DGFNet

- 入口：`COMP/DGFNet/train_hsi_dgfnet.py`；解析器 `train_hsi_dgfnet.py:640-667`。
- 关键 flag：`--dataset`、`--data-root`、`--output-root`、`--split-mode`、`--patch-size`、`--token-patch-size`、`--pca-components`、`--embed-dim`、`--epochs`、`--batch-size`、`--eval-batch-size`、`--lr`、`--weight-decay`、`--early-stop-patience`、`--scheduler-patience`、`--scheduler-factor`、`--gpu`、`--num-workers`、`--seed`、`--max-*-samples`、`--save-prediction-map`。
- 硬约束：`--patch-size` 必须等于 13，否则 ValueError（`train_hsi_dgfnet.py:407-408`）。
- 输出：`<out>/<dataset>/patch_<p>_<splitmode>_train_<count>/<timestamp>/summary.json`（`build_result_dir` `train_hsi_dgfnet.py:392-398`；summary `598-630`），`best_model.pt`（`562-563`）。
- 指标：**0–1**；逐类/CM 在 `test_metrics`；`best_epoch` 有；`history` 有逐 epoch train/val loss/OA/lr。
- 缺口：无 `--device`，只能 `--gpu <int>`；每次新建 timestamp 目录；分类图需 flag，产物同 CSPT 命名。

### 4.6 SSEFN

- 入口：`COMP/SSEFN/train.py`；解析器 `get_parser()` `train.py:36-59`。
- 关键 flag：`--dataset`、`--data-root`、`--output-root`、`--split-mode`、`--seed`、`--patch-size`、`--EPOCHS`、`--batch_size`、`--learning_rate`、`--model_flag`、`--use_att`、`--dropout_rate`、`--save_folder_name`、`--train_num`、`--val_num`、`--fusion_mode`、`--save-prediction-map`、`--prediction-chunk-size`。
- 输出：`work_dir = output_root or ./work_dir/<save_folder_name>`；实际固定为 `<work_dir>/SSEFN/run/`（`train.py:82, 122-139`）。`result.txt` 写 OA/AA/kpp/逐类（`train.py:320-328`）；`best.pth` 按 val loss（`train.py:250-251`）；分类图需 flag（`train.py:330-377`）。
- 指标：**0–1**；逐类在 result.txt；无 CM；无 best epoch；无 history。
- blocker：无 `--lr`（用 `--learning_rate`）；无 `--runs`；无 `--device`，硬编码 `cuda:0`（`train.py:61`）；`--model_flag in {2,3,4}` 会强制 `batch=128`，`{2,5}` 会翻倍 epoch（`train.py:105-113`），平台参数表单需提示；输出目录固定，重复跑会覆盖；`--use_att` 用 `type=bool`，传 `"False"` 仍为 True。

### 4.7 HGTFN

- 入口：`COMP/HGTFN/main.py`；解析器 `build_argparser()` `main.py:42-64`。
- 关键 flag：`--dataset`、`--data-root`、`--output-root`、`--split-mode`、`--seed`、`--seed-list`、`--runs`、`--epochs`、`--learning-rate`、`--superpixel-scale`、`--pca-components`、`--key-pixel-ratio`、`--top-k`、`--token-chunk-size`、`--eval-interval`、`--patience`、`--patch-size`、`--no-save-map`、`--no-save-segmentation`。
- 输出：`<out>/summary.json` 与 `metrics.json`（`main.py:629-660`），`<out>/model/best_model.pt`（`main.py:548-550`），分类图 `<out>/HGCN-MHF_<dataset>_<train_num>_<oa>.png`（`main.py:588-590`）。
- 指标：**0–100**；逐类有；**无 CM**；**无 best epoch**；无逐 epoch JSON；`--runs > 1` 时 metrics 为多 seed 均值/标准差，checkpoint 只保留最后一个 seed。
- blocker：无 batch 概念/flag；无 device flag，硬编码 `cuda:0`（`main.py:87`）；`--patch-size` 不参与图构建；分类图文件名含 OA 小数，glob 需 `HGCN-MHF_*.png`；`--seed-list` 会截断到 `--runs` 长度。

### 4.8 SCMT

- 入口：`COMP/SCMT/src/workflow.py`；解析器 `build_argparser()` `workflow.py:180-208`。
- 关键 flag：`--config`（可重复）/`--configs`、`--dataset`、`--data-root`、`--output-root`、`--split-mode`、`--seed`、`--val-ratio`、`--epochs`、`--patch-size`、`--train-count-per-class`、`--sample-size`、`--save-prediction-map`。
- 无 CLI 的参数：batch（`data.batch_size`，默认 200）、lr（`train.lr`，默认 5e-4）、模型结构（`net.*`：`trainer/use_mask/depth/dim/mlp_dim/heads/kernal/padding/n_head/ctx_len/n_attn/head_size/n_embd/n_embd1/n_ffn/tiny_attn/tiny_head`）只存在于 `src/params_use/*.json`；`--dataset` 时 `apply_overrides` 会把 dataset/patch/seed/num_classes 等覆盖到所选 config，不会自动切换到 `whu_hi_honghu_10_patch13.json`（`workflow.py:88-139`）。
- 输出：`<out>/<uniq_name>_test_<timestamp>.json`，含 `epoch_loss`、`param`、`eval.{oa,aa,kappa,each_acc,confusion,classification}`（`src/utils.py:87-105`；样例 JSON 的 eval 为 0–100）。
- 缺口：**无 checkpoint**（全仓无 `torch.save`）；无 best epoch；无逐 epoch OA/AA（只有 `epoch_loss`）；`--output-root` 只决定前缀，同名多次调用会产生多个 timestamp JSON，适配器需取最新；**不传 `--config` 时 `resolve_cli_config_names` 返回 3 个默认 config（Indian/PaviaU/HongHu），即使传了 `--dataset` 也会对同一数据集跑 3 遍并产生 3 份同前缀 JSON**（`workflow.py:210-216`），平台必须显式只传一个 `--config`（例如 `whu_hi_honghu_10_patch13.json`）。

### 4.9 CSCANet-main

- 入口：`COMP/CSCANet-main/model/train.py`；解析器 `parse_args()` `train.py:236-270`。
- 关键 flag：`--dataset`、`--split-mode`、`--sample-size`、`--train-count-per-class`、`--val-count-per-class`、`--batch-size`、`--patch-size`、`--pca-components`、`--epochs`、`--iterations`、`--seed`、`--val-ratio`、`--output-root`。
- 无 CLI：**lr 硬编码 5e-4**（`train.py:947`）；**无 data-root flag**（只读 `HSI_DATA_ROOT`，`train.py:44`）；**无 device flag**，硬编码 `cuda:0`（`train.py:944`）；模型结构固定为 `CSCANet(num_classes)`，仅 `--pca-components` 控制输入 PCA。
- 输出：`<out>/report/CSCANet_<run_tag>.txt`（`train.py:1093-1101`）；`<out>/cla_pth/<run_tag>/<run_tag>_<iter>.pth`（`1125-1128`）；`<out>/classification_maps/<run_tag>_predictions_<iter>.png/.eps` 与 `_gt.png`（`get_cls_map.py:80-95`）。
- 指标：**0–100** 文本；逐类在 classification report；`Best Epoch` 在文本；无 JSON。
- blocker：`--iterations` 默认 10，单次调用会产出 10 份 checkpoint/map/报告行，平台应显式 `--iterations 1`；report tag 是 `PU/BW/KSC` 等缩写，不是完整 dataset 名；CSV/JSON 需自写 parser。

### 4.10 DBMGNet

- 入口：`COMP/DBMGNet/demo_DBMGNet.py`；解析器 `demo_DBMGNet.py:76-100`。
- 关键 flag：`--dataset`、`--data-root`、`--split-mode`、`--output-root`、`--flag_test {test,train}`、`--gpu_id`、`--seed`、`--batch_size`、`--max-*-samples`、`--test_freq`、`--patches`/`--patch-size`、`--band_patches`、`--dual`、`--epoches`、`--learning_rate`、`--gamma`、`--weight_decay`、`--load`；模型结构无 CLI（`DBMGNet(channels, num_classes, image_size, num_layers=1)` 固定）。
- 输出：权重 `<out>/<dataset>/bs<batch>_lr<lr>_epoch<ep>_testF<tf>_patch<p>.pth`（`demo_DBMGNet.py:713`）；日志固定 `logs/DBMGNet.log`（cwd 相对，`31-32`）；分类图仅 `--flag_test test` 时 `<out>/<dataset>/mamba.png`（`672-680`）。
- 指标：**0–1**，只在日志/stdout；逐类在 `All_Accuracy` 行；CM 无；best epoch 在 `BestEpoch` 行；**无 JSON**。
- blocker：日志写入 `./logs/DBMGNet.log`，若 cwd=repo 会写外部仓库；但代码又依赖 `./data/AVIRIS_colormap.mat` 和本地 `models` 包，不能简单换 cwd。平台需要仓库副本/沙箱，或接受该日志写入。模型硬编码 `.cuda()`（`demo_DBMGNet.py:550`），无 CPU。

### 4.11 IEEE_TGRS_SpectralFormer

- 入口：`COMP/IEEE_TGRS_SpectralFormer/demo.py`；解析器 `demo.py:62-86`。
- 关键 flag：`--dataset`、`--data-root`、`--output-root`、`--split-mode`、`--flag_test {test,train}`、`--mode {ViT,CAF}`、`--gpu_id`、`--seed`、`--batch_size`、`--test_freq`、`--patches`/`--patch-size`、`--band_patches`、`--epoches`、`--learning_rate`、`--gamma`、`--weight_decay`、`--save-prediction-map`；ViT 结构在代码中固定为 `dim=64, depth=5, heads=4, mlp_dim=8, dropout=0.1, emb_dropout=0.1`（`demo.py:506-520`）。
- 输出：`<out>/summary.txt`（`demo.py:577-579`），格式 `OA: .. | AA: .. | Kappa: ..` + 逐类数组；分类图需 flag（`580-602`）；test 模式产物 `matrix.mat`（`549`）。
- 指标：**0–1**；逐类有；**无 CM**；**无 best epoch**；无 history；**无 checkpoint**（全仓无 `torch.save`）。
- blocker：无 `--device`，`--gpu_id` + 硬编码 `.cuda()`；`--flag_test test` 加载仓库级 `ViT.pt`/`SpectralFormer_pixel.pt`/`SpectralFormer_patch.pt`，不是本次训练产物；平台只能做训练+导出，不能从 run 权重恢复。

### 4.12 SS_Mamba

- 入口：`COMP/SS_Mamba/main.py`；参数在 `COMP/SS_Mamba/config.py`。
- 关键 flag：`--dataset`、`--data_dir`、`--train_num`、`--split-mode`、`--train-count-per-class`、`--sample-size`、`--seed`、`--val-ratio`、`--runs`、`--output-root`、`--no-train-as-val`、`--val_num`、`--windowsize`、`--batch_size`、`--epoch`、`--lr`、`--drop_rate`、`--lr_decay`、`--lr_milestones`、`--model_id {0,1,2}`、`--spe_windowsize`、`--spa_patch_size`、`--spe_patch_size`、`--hid_chans`、`--embed_dim`、`--depth`、`--use_bi`、`--use_global`、`--use_cls`、`--use_fu`、`--paper_protocol`。
- 输出：`<out>/<net>_<date>_<dataset>_..._end.txt` 和同名 `.npy`（`main.py:138-142`；`util.py:129-159`）；分类图 PNG `<out>/<dataset>_<date>_<num>_OA_<oa>_<model>.png`（`generate_pic.py:60`）。
- 指标：**0–1**；文本有 OA/AA/Kappa、逐类均值、平均 CM；**无 best epoch**；**无 checkpoint**（全仓无 `torch.save`）。
- blocker：无 `--device`；无 JSON；`--model_id 0/1/2` 对应 1D/2D/SS 三种结构；模型参数多，平台表单可暴露 `model_id/embed_dim/depth/windowsize`。

### 4.13 Mamba-in-Mamba

- 入口：`COMP/Mamba-in-Mamba/main.py`；参数 `main.py:80-270`。
- 关键 flag：`--dataset`、`--model`（无 choices，常用 `MiM-v3`）、`--folder`、`--cuda`、`--runs`、`--seed`、`--restore`、`--output_root`、`--training_sample`、`--sampling_mode`、`--sampling_protocol {original,wdssmamba,mainline}`、`--split_mode`、`--train_count_per_class`、`--sample_size`、`--val_ratio`、`--train_set`、`--test_set`、`--epoch`、`--patch_size`、`--lr`、`--class_balancing`、`--batch_size`、`--test_stride`、`--skip_full_inference`、`--save-prediction-map`、`--flip_augmentation`、`--radiation_augmentation`、`--mixture_augmentation`；模型深度/宽度等由 `models.get_model(name)` 内置默认值决定，无 CLI。
- 输出：**无 summary JSON**；checkpoint `<out>/<snake_model>/<dataset>/<timestamp>_epoch<E>_<metric>.pth`（`models.py:1699, 1801-1811`，每 `max(1, epoch//20)` 个 epoch 存一次）；`--skip_full_inference` 且未开 `--save-prediction-map` 时写 `<out>/pilot_summary.txt`；分类图需 flag（`main.py:670-690`）。
- 指标：**Accuracy 0–100，Kappa 0–1，F1 0–1，无 AA**（`utils.py:427-480`）；逐类 F1 只在 stdout；CM 只在 stdout；无 best epoch。
- blocker：`--model` 实际必填；`--output_root` 是下划线命名；checkpoint 很多且非 best，平台需按文件名 epoch/metric 选；`timm` 需仓库内 vendored 包，`mamba_ssm` 有本地回退。

### 4.14 IEEE_TGRS_GCN

- 规范入口：`COMP/IEEE_TGRS_GCN/train_unified_gcn.py`（不是旧版 `GCN.py`/`HSI_GCN/*`）。
- 关键 flag：`--dataset`、`--data-root`、`--split-mode`、`--train-count-per-class`、`--sample-size`、`--val-ratio`、`--no-train-as-val`、`--seed`、`--runs`、`--patch-size`（占位）、`--pca-components`、`--hidden-dim`、`--dropout`、`--batch-norm-momentum`、`--knn-k`、`--heat-kernel-sigma`、`--epochs`、`--batch-size`、`--eval-batch-size`、`--learning-rate`、`--weight-decay`、`--lr-decay-steps`、`--lr-gamma`、`--eval-interval`、`--device {cuda,cpu}`、`--output-root`、`--max-*-samples`、`--save-prediction-map`。
- 输出：`<out>/run_XX_seed_<seed>/run_summary.json`、`metrics.json`（`train_unified_gcn.py:480-483`），TF checkpoint `<run>/model.ckpt*`（`422`），根 `<out>/summary.json`/`metrics.json`（`563-566`）。
- 指标：**0–100**；逐类/CM/best_epoch/history 都有。
- blocker：TF1 图 API（`tf.compat.v1`，`train_unified_gcn.py:14-31`）；四个 conda env 都无 TF；需 `$HOME/lab/.venvs/compare_tf` + `LD_LIBRARY_PATH`（现有 launcher 用 `append_python_nvidia_libs`）；`--patch-size` 不影响模型（center spectra）；checkpoint 是 TF 多文件，不能当 `.pt` 加载。

---

## 5. 非可训练仓库

- `COMP/3D_deepLearning_for_hyperspectral_images`
  - 只有 README、Caffe `.prototxt`、`.caffemodel`/`.solverstate` 和 `Network description`；50 个文件里没有 `.py`/`.sh` 训练入口。
  - 结论：Caffe-only，无法接入 `common_hsi` 或平台统一训练器；在模型矩阵中标记“无 Python 训练入口/Caffe only”。
- `COMP/S2CIFTNet`
  - 只有 `README.md`，内容为 `The code is being organized`；无可运行代码。
  - 结论：不可运行，标记“无代码”。

---

## 6. 适配建议与风险

1. **统一输出根**：CSPT/CSPT2/WD/NoCode/DGFNet/SSEFN/HGTFN/SCMT/CSCANet/DBMGNet/SpectralFormer/SS_Mamba/MiM 都接受输出根参数；只有 DBMGNet 的日志固定写 `<cwd>/logs/DBMGNet.log`，需要沙箱 cwd 或仓库副本。CSCANet 没有 data-root flag，必须传 `HSI_DATA_ROOT`。
2. **一次调用一个 run**：CSPT、CSPT2、WD、HGTFN、SS_Mamba、MiM、GCN 有 `--runs`，适配器应固定 `1`（`CSPT2`/`SS_Mamba` 默认 10，`HGTFN` 默认 3）；CSCANet 必须 `--iterations 1`（默认 10）；NoCode/DGFNet/SSEFN/DBMGNet/SpectralFormer 本身单 run；SCMT 必须显式只传一个 `--config`，否则默认跑 3 个 config。
3. **指标 scale 必须按仓库配置**：0–1 的五个（DGFNet/SSEFN/DBMGNet/SpectralFormer/SS_Mamba）与 0–100 的其余仓库不能共用同一个归一化；MiM 是混合 scale。
4. **结果解析优先级**：
   - 有 JSON：CSPT、CSPT2、WD、NoCode、DGFNet、HGTFN、SCMT、GCN。
   - 只有文本：SSEFN（result.txt）、CSCANet（report txt）、DBMGNet（日志）、SpectralFormer（summary.txt）、SS_Mamba（_end.txt）、MiM（stdout）。
5. **无 checkpoint 的仓库**（CSPT2/SCMT/SpectralFormer/SS_Mamba）不能承诺“从权重重新推理/阶段对比”；平台模型矩阵应显示“仅最终指标/无权重”。
6. **无分类图的仓库**（CSPT/CSPT2/NoCode）只能显示“无分类图”；DBMGNet 只有 test 模式有图；GCN/SSEFN 等需显式 flag。
7. **只读风险**：`DBMGNet` 会写 `logs/` 到 cwd，`CSCANet` 会在 `output_root` 下建固定子目录，`HGTFN`/`SSEFN` 的 checkpoint 会覆盖同名文件；平台若要求外部仓库只读，应为每个 run 使用独立 output_root，并避免 cwd 指向仓库（DBMGNet 例外，需要副本/沙箱）。
8. **环境建议**：PyTorch 模型统一用 `Mamba_test`；GCN 用 `$HOME/lab/.venvs/compare_tf`。不要为单个模型新建环境前先验证 `Mamba_test`，因为它已覆盖除 TF 外的全部依赖。

---

## 7. 待确认/缺口

- 未运行真实训练，所有 scale/字段来自代码与既有 result 样例，未对全部数据集逐一验证。
- `CSPT2` 的逐类精度只在 `confusion_matrix.npz`，平台是否支持 npz 解析需确认。
- `CSCANet`/`DBMGNet`/`SSEFN`/`SpectralFormer`/`SS_Mamba`/`MiM` 的文本解析器尚未实现；字段位置已在上表给出，但文本格式对版本敏感。
- `HGTFN` 的多 seed summary 是均值/标准差，单 seed 明细只存在 stdout；若平台需要逐 seed 对比，需改为一次一个 seed 调用。
- `Mamba-in-Mamba` 的 `--model` 没有 choices，平台需要维护受支持模型白名单（至少 `MiM-v3`）；`Houston2018`/`Houston2013` 等非统一数据集未验证。
- `IEEE_TGRS_GCN` 的 `prepare_unified_data.py` 仍存在，但当前 `train_unified_gcn.py` 直接读统一数据，不再依赖旧 `HSI_CNN/*.mat`；旧 `GCN.py`/`HSI_GCN` 仍硬编码通道数/类别数/7×7，不能直接用于 4 数据集 × patch13。
