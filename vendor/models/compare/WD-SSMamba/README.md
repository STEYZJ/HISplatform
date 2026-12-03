# WD-SSMamba Reproduction

This repository contains a from-scratch PyTorch reproduction of
"Wavelet Decomposition-Based Spectral-Spatial Mamba Network for
Hyperspectral Image Classification" (IEEE TGRS 2025).

The implementation follows the paper defaults:

- FE block = `WSC + SWC`
- one `HyperMamba` block
- patch size `8`
- `AdamW`, learning rate `1e-3`, weight decay `0.05`
- batch size `128`
- `250` epochs
- eight-way train-time augmentation
- paper train/val/test sample counts from Tables I-IV

The current local training default is:

- dataset root `/home/lzj/lab/Mamba_test/dataset`
- patch size `13x13`

## Environment

The code is written for the local environment already available on this
machine:

`/home/lzj/miniconda3/envs/SS_Mamba/bin/python`

The main runtime dependencies are:

- `torch`
- `scipy`
- `numpy`
- `mamba_ssm`
- `causal_conv1d`

In the local `SS_Mamba` environment on this machine, the installed
`mamba_ssm` build is CUDA-oriented. Run the reproduction with
`--device cuda`.

## Datasets

By default the code reads datasets from:

`/home/lzj/lab/Mamba_test/dataset`

Supported paper datasets:

- `PaviaU`
- `WHU-Hi-LongKou`
- `WHU-Hi-HongHu`
- `Houston`

## Houston Official Split

Detailed notes for the Houston official split integration are stored in:

`official_splits/Houston/README.md`

## Run

Single dataset, one seed:

```bash
/home/lzj/miniconda3/envs/SS_Mamba/bin/python train.py \
  --dataset PaviaU \
  --epochs 250 \
  --runs 1 \
  --device cuda
```

Paper-style multi-run average:

```bash
/home/lzj/miniconda3/envs/SS_Mamba/bin/python train.py \
  --dataset PaviaU \
  --epochs 250 \
  --runs 10 \
  --device cuda
```

Houston with the official split:

```bash
/home/lzj/miniconda3/envs/SS_Mamba/bin/python train.py \
  --dataset Houston \
  --split official \
  --epochs 250 \
  --runs 1 \
  --device cuda
```

All paper datasets:

```bash
for ds in PaviaU WHU-Hi-LongKou WHU-Hi-HongHu Houston; do
  /home/lzj/miniconda3/envs/SS_Mamba/bin/python train.py \
    --dataset "$ds" \
    --epochs 250 \
    --runs 10 \
    --device cuda
done
```

## Outputs

Results are written under:

`outputs/<dataset>/`

For Houston official-split runs, results are written under:

`outputs/Houston_official/`

Each run saves:

- `summary.json`
- `best.pt`

The dataset-level folder also saves:

- `aggregate.json`

The aggregate file reports mean and standard deviation of OA, AA, and
Kappa together with the gap to the paper target.
