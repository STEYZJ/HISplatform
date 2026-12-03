## Spectral-Spatial Mamba for Hyperspectral Image Classification

This repository contains the training code for the paper "Spectral-Spatial Mamba for Hyperspectral Image Classification".

### Project layout

- `main.py`: training and evaluation entrypoint
- `model.py`: 1D / 2D / spectral-spatial Mamba model definitions
- `mamba.py`: selective scan based SSM block
- `data_read.py`: dataset loading, preprocessing, train/val/test split
- `generate_pic.py`: classification map export

### Dependencies

The code requires:

- Python 3.10
- PyTorch with CUDA 11.8
- `mamba-ssm`
- `timm`
- `einops`
- `numpy`
- `scipy`
- `scikit-learn`
- `matplotlib`

For a reproducible CUDA 11.8 setup, use [requirements-cu118.txt](/home/lzj/lab/SS_Mamba/requirements-cu118.txt) together with [scripts/setup_cuda118.sh](/home/lzj/lab/SS_Mamba/scripts/setup_cuda118.sh).

### Environment setup

If you already have a conda environment named `SS_Mamba`, the most reliable setup path is:

```bash
conda activate SS_Mamba
bash scripts/setup_cuda118.sh
```

Why the script exists:

- it installs the CUDA 11.8 PyTorch stack
- it pins a `transformers` version compatible with `torch 2.2`
- it builds `causal-conv1d` and `mamba-ssm` from official GitHub source tarballs, which is more reliable than the PyPI route on some machines

### Dataset layout

By default the project now reads data from `/home/lzj/lab/Mamba_test/dataset`, or from `SS_MAMBA_DATA_DIR` / `--data_dir` if provided.

Expected structure:

```text
/home/lzj/lab/Mamba_test/dataset/
├── Indian_pines/
│   ├── Indian_pines_corrected.mat
│   └── Indian_pines_gt.mat
├── PaviaU/
│   ├── PaviaU.mat
│   └── PaviaU_gt.mat
└── Houston/
    ├── Houston.mat
    └── Houston_GT.mat
```

Supported dataset aliases include `IndianPines`, `Indian Pines`, `PaviaU`, and `Houston`.

### Run

Default run:

```bash
conda activate SS_Mamba
python main.py --dataset PaviaU
```

Useful options:

```bash
python main.py --dataset "Indian Pines" --train_num 20 --windowsize 13 --val_num 0
python main.py --dataset PaviaU --train_num 20 --windowsize 13 --val_num 0
python main.py --dataset Houston --train_num 20 --windowsize 13 --val_num 0
bash scripts/run_train20_patch13.sh
```

Sampling behavior:

- `train_num` means `n` training samples per class
- `val_num=0` means no separate validation split; all remaining labeled samples are used for testing
