# DGFNet Round 20260415_030151

This folder archives the latest `tmux` run started on `2026-04-15`.

## Setting

- Model: `DGFNet`
- Data root: `/home/lzj/lab/Mamba_test/dataset`
- Patch size: `13 x 13`
- Sampling rule:
  - `PaviaU-30`: sample `30` labeled pixels per class for training
  - `Houston-50`: sample `50` labeled pixels per class for training
  - `WHU-Hi-HongHu-50`: sample `50` labeled pixels per class for training
- GPU: `cuda:1`

## Results

| Dataset | Best Epoch | OA | AA | Kappa |
|---|---:|---:|---:|---:|
| PaviaU | 16 | 0.9241 | 0.9166 | 0.8995 |
| Houston | 8 | 0.9513 | 0.9566 | 0.9472 |
| WHU-Hi-HongHu | 8 | 0.9314 | 0.9423 | 0.9140 |

## Files

- `aggregate_summary.json`: merged summary for all three runs
- `PaviaU_summary.json`: detailed result for `PaviaU-30`
- `Houston_summary.json`: detailed result for `Houston-50`
- `WHU-Hi-HongHu_summary.json`: detailed result for `WHU-Hi-HongHu-50`
- `dgfnet_triplet_20260415_030149.log`: original `tmux` log
