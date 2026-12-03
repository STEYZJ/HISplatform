# 模型就绪矩阵

生成时间：2026-12-03。`status` 来自平台 doctor；`实际 smoke` 表示本机真实 1 epoch（原生 MLP/1D-CNN 为 2–3 epoch）跑通过。

| slug | 名称 | 家族 | 类型 | 状态 | 实际 smoke | 支持数据集 | 逐 epoch | 分类图 | checkpoint | 运行环境 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cnn1d` | 1D-CNN | CNN | 原生 | ready | 是 | 全部 | 是 | 是 | 是 | hsi-platform |
| `cnn2d` | 2D-CNN | CNN | 原生 | ready | 否 | 全部 | 是 | 是 | 是 | hsi-platform |
| `cnn3d` | 3D-CNN | CNN | 原生 | ready | 否 | 全部 | 是 | 是 | 是 | hsi-platform |
| `hybridsn` | HybridSN | CNN | 原生 | ready | 否 | 全部 | 是 | 是 | 是 | hsi-platform |
| `mlp` | MLP | Classical | 原生 | ready | 是 | 全部 | 是 | 是 | 是 | hsi-platform |
| `svm` | SVM (RBF) | Classical | 原生 | ready | 否 | 全部 | 是 | 是 | 是 | hsi-platform |
| `no_code_dbhgcn` | DB-HGCN | GCN | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `hgtfn` | HGTFN | GCN | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 是 | 是 | conda:Mamba_test |
| `no_code_plgcn` | PLGCN | GCN | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `ieee_tgrs_gcn` | miniGCN (IEEE TGRS) | GCN | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 否 | $HOME/lab/.venvs/compare_tf/bin/python |
| `no_code_mscdm` | MSCDM | Mamba | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `mamba_in_mamba` | Mamba-in-Mamba | Mamba | 外部 | ready | 是 | Botswana, Indian_pines, KSC, Pavia, PaviaU, Salinas | 否 | 是 | 是 | conda:Mamba_test |
| `ss_mamba` | SS-Mamba | Mamba | 外部 | ready | 是 | Botswana, Houston, HoustonU, Indian_pines, KSC, Pavia, PaviaU, WHU-Hi-LongKou | 否 | 是 | 否 | conda:Mamba_test |
| `wd_ssmamba` | WD-SSMamba | Mamba | 外部 | ready | 是 | Botswana, Houston, KSC, PaviaU, WHU-Hi-HongHu, WHU-Hi-LongKou | 是 | 是 | 是 | conda:Mamba_test |
| `no_code_bissformer` | BiSSFormer | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `cscanet` | CSCANet | Transformer | 外部 | ready | 是 | Botswana, Houston, KSC, PaviaU, WHU-Hi-HanChuan, WHU-Hi-HongHu, WHU-Hi-LongKou | 否 | 是 | 是 | conda:Mamba_test |
| `cspt` | CSPT | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `cspt2` | CSPT2 | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 否 | conda:Mamba_test |
| `dbmgnet` | DBMGNet | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `dgfnet` | DGFNet | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 是 | 是 | 是 | conda:Mamba_test |
| `no_code_miefsl` | MIEFSL | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `no_code_s2dbft` | S2DBFT | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 否 | 是 | conda:Mamba_test |
| `scmt` | SCMT | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 是 | 否 | conda:Mamba_test |
| `ssefn` | SSEFN | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 是 | 是 | conda:Mamba_test |
| `spectralformer` | SpectralFormer | Transformer | 外部 | ready | 是 | Botswana, KSC, PaviaU, WHU-Hi-LongKou | 否 | 是 | 否 | conda:Mamba_test |

## 说明

- `ready` 表示入口文件、Python 解释器和关键 import 通过 doctor。
- 论文代码标注：`源码` = 论文/作者已公开官方代码（`cnn3d`、`hybridsn`、`cscanet`、`dbmgnet`、`dgfnet`、`hgtfn`、`ieee_tgrs_gcn`、`mamba_in_mamba`、`spectralformer`、`ss_mamba`、`ssefn`）；`复现` = 无公开官方代码，按论文复现（`svm`、`mlp`、`cnn1d`、`cnn2d`、`cspt`、`cspt2`、六个 NoCode 模型、`scmt`、`wd_ssmamba`）。该标注来自 `models.code_availability`，与模型库卡片一致。
- 19 个外部模型全部完成真实 1 epoch smoke（PaviaU）；原生 MLP/1D-CNN 已在 Indian Pines 真实训练。SVM/2D-CNN/3D-CNN/HybridSN 尚未做真实 GPU smoke。
- `ieee_tgrs_gcn` 使用 TensorFlow 1.x 兼容环境（`$HOME/lab/.venvs/compare_tf`），CPU smoke 通过；GPU 受 TF/CUDA 兼容性限制，当前默认 CPU。
- CSPT2/SCMT/SpectralFormer/SS_Mamba 没有 checkpoint；CSPT/CSPT2/NoCode 没有分类图；这些能力缺口在表中如实标记。
- 外部模型默认使用 `Mamba_test` conda 环境；平台本身使用 `hsi-platform`。
