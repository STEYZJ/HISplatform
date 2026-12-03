# CSCANet
PyTorch implementation of "[Hyperspectral image classification via cascaded spatial cross-attention network]" in IEEE TIP2025

The core code has been published. Thank you for your attention!

## Environment

This project has been verified with Python 3.10 in the `CSCA` conda environment.

Install dependencies in the existing environment:

```bash
conda activate CSCA
python -m pip install numpy scipy scikit-learn matplotlib einops
python -m pip install torch --index-url https://download.pytorch.org/whl/cu118
```

You can also recreate the basic environment from:

```bash
conda env update -n CSCA -f environment.yml
```

## Dataset

The training script now supports fixed-count sampling instead of the old percentage split.

Datasets should be placed under `model/data/<dataset-name>/`.

The repository already contains:

```text
model/data/WHU-Hi-HanChuan/
model/data/WHU-Hi-HongHu/
```

The default run uses the WD-SSMamba paper protocol on `WHU-Hi-HongHu`.

If you want to add more paper-protocol datasets later, the expected layout is:

```text
model/data/PaviaU/PaviaU.mat
model/data/PaviaU/PaviaU_gt.mat
model/data/WHU-Hi-LongKou/WHU_Hi_LongKou.mat
model/data/WHU-Hi-LongKou/WHU_Hi_LongKou_gt.mat
model/data/Houston/Houston.mat
model/data/Houston/Houston_GT.mat
```

## Train

Run from the repository root:

```bash
conda activate CSCA
MPLCONFIGDIR=/tmp/matplotlib python -m model.train
```

This default command runs:

```text
dataset = WHU-Hi-HongHu
split-mode = paper_protocol
```

Switch back to the local HanChuan benchmark with a fixed predefined split:

```bash
conda activate CSCA
MPLCONFIGDIR=/tmp/matplotlib python -m model.train \
  --dataset WHU-Hi-HanChuan \
  --split-mode predefined \
  --sample-size 100
```

For `WHU-Hi-HanChuan`, this command now uses a dataset-specific rule:

```text
Train100: sample 20 per class for training
Test100: sample 0.5% for validation
Test100: remaining 99.5% for testing
```

Other useful options:

```bash
python -m model.train --dataset WHU-Hi-HongHu --split-mode paper_protocol
python -m model.train --dataset WHU-Hi-HongHu --split-mode predefined --sample-size 100
python -m model.train --dataset WHU-Hi-HanChuan --split-mode fixed_count --train-count-per-class 20 --val-count-per-class 5
```

Outputs are written to:

```text
cla_pth/
classification_maps/
report/
```
