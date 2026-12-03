# No-Code HSI Paper Reproductions

This directory contains hand reproductions for papers in
`/home/lzj/lab/Mamba_test/论文/要用的论文` where no official public code was
found. Existing official or already reproduced repositories, especially
`WD-SSMamba`, are not modified.

All models in this directory use the shared comparison data layer in
`../common_hsi`: datasets are limited to Botswana, PaviaU, KSC, and
WHU-Hi-LongKou; `--patch-size` defaults to 13; `--split-mode auto` follows the
Mamba_test mainline rule of using predefined Train/Test files when present and
falling back to `stratified_fixed_count` otherwise.

## Included Models

- `mscdm`: CNN with Multiscale Convolution and DPP-diversified Deep Metric
  Learning. Supports `--mscdm-mode 1d|2d|3d`; default is the paper's 3-D
  spectral-spatial branch.
- `miefsl`: Few-Shot Learning With Mutual Information Enhancement. Includes
  the adaptive HSI-to-RGB spatial extractor, spectral 1-D ResNet branch, MIE
  contrastive loss, and prototypical utilities.
- `plgcn`: Prototype Learning + GCN active-learning reproduction. The training
  entry trains the compact HybridSN-like backbone; PLGCN sampling utilities are
  implemented in `repro_hsic/models/plgcn.py`.
- `bissformer`: Binary Spectral-Spatial Transformer with SpeIM, SpaIM, and
  information-enhanced weight binarization via straight-through binary weights.
- `s2dbft`: Spectral-Spatial Dual-Branch Fusion Transformer with SPAEM, SPEEM,
  SAM, MHS3A/FSSM, and adaptive branch fusion.
- `dbhgcn`: Dual-Branch Hypergraph Convolutional Network with SLIC
  superpixels, multihop constrained hyperedges, SSRFM, two HGCN branches, and
  cross-attention fusion.

## Usage

Run from this directory:

```bash
python3 train.py --model bissformer --dataset PaviaU --epochs 50 --device cuda
python3 train.py --model s2dbft --dataset KSC --epochs 50 --pca-components 30
python3 train.py --model mscdm --dataset Botswana --mscdm-mode 3d --patch-size 13
python3 train.py --model dbhgcn --dataset WHU-Hi-LongKou --epochs 400 --superpixels 400
```

The default data root is `/home/lzj/lab/Mamba_test/dataset`; override it with
`--data-root` or `HSI_DATA_ROOT`.

For quick checks:

```bash
python3 train.py --model s2dbft --dataset PaviaU --epochs 1 --max-train-samples 32 --max-val-samples 16 --max-test-samples 32 --device cpu --num-workers 0
```

## Notes

These are faithful engineering reproductions from the papers' architecture and
training descriptions, not official releases. DB-HGCN can consume a precomputed
CLIP semantic confidence map via `--semantic-npy HxWxC.npy`; if omitted, the
semantic branch falls back to PCA plus zero semantic channels so the hypergraph
pipeline remains runnable without downloading CLIP weights.
