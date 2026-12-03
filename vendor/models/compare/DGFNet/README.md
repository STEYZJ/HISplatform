# DGFNet

## Overview

DGFNet is a hyperspectral image classification model that uses a dynamic gating module to adaptively fuse multi-scale spatial features and channel-spatial attention features.

This repository currently contains a standalone model definition in [`DGFNet.py`](./DGFNet.py) plus a lightweight smoke-test entrypoint that runs a forward pass and reports parameters, FLOPs, and latency.

## Environment

This project has been prepared for `conda` and NVIDIA GPUs with CUDA 11.8.

### Option 1: use the provided conda environment file

```bash
conda env create -f environment.yml
conda activate DGFNet
```

### Option 2: install from the requirements file into an existing environment

```bash
conda create -n DGFNet python=3.10 -y
conda activate DGFNet
python -m pip install -r requirements-cu118.txt
```

## Quick Check

Run the built-in smoke test:

```bash
python DGFNet.py
```

If CUDA is available, the script will run on GPU automatically. Otherwise it falls back to CPU.

## Training On Real Datasets

The local machine already contains the following datasets under `/home/lzj/lab/Mamba_test/dataset`:

- `PaviaU`
- `Houston`
- `WHU-Hi-HongHu`

The training script performs PCA to `30` components automatically so it matches the `DGFNet` input definition, then extracts classification patches around labeled pixels.
All three datasets use the same split rule: sample exactly `n` labeled pixels per class as the training set, and use the remaining labeled pixels as the test set.

### Single run

```bash
conda activate DGFNet
python train_hsi_dgfnet.py --dataset PaviaU --train-count-per-class 30 --patch-size 13
python train_hsi_dgfnet.py --dataset Houston --train-count-per-class 50 --patch-size 13
python train_hsi_dgfnet.py --dataset WHU-Hi-HongHu --train-count-per-class 50 --patch-size 13
```

Notes:

- The data root is `/home/lzj/lab/Mamba_test/dataset` by default.
- No `TrainXX/TestXX.mat` split files are used during training.
- `PaviaU-30`, `Houston-50`, and `WHU-Hi-HongHu-50` all mean "sample `n` training pixels per class".
- Results are saved under `runs/<dataset>/.../summary.json`.

### Run the requested triplet in sequence

```bash
conda activate DGFNet
python run_requested_experiments.py --patch-size 13
```

## Notes

- The default example input shape is `(batch, 1, 30, 32, 32)`.
- `Enhanced_DGFNet_Factory()` now covers the aliases used by the training script, including `PaviaU`, `Houston`, and `WHU-Hi-HongHu`.

## License

This project is released under the MIT License.
