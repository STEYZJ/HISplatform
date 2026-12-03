#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

export MPLCONFIGDIR="${MPLCONFIGDIR:-/tmp/matplotlib}"

DATA_DIR="${SS_MAMBA_DATA_DIR:-/data2/lzj/lab/Mamba_test/dataset}"
COMMON_ARGS=(
  --data_dir "${DATA_DIR}"
  --model_id 2
  --train_num 20
  --val_num 0
  --windowsize 27
  --spe_windowsize 3
  --spa_patch_size 3
  --spe_patch_size 2
  --batch_size 256
  --epoch 180
  --lr 0.0005
  --lr_decay 0.5
  --lr_milestones 80,160
  --embed_dim 64
  --hid_chans 64
  --depth 4
  --use_bi true
  --use_fu true
  --paper_protocol true
)

DATASETS=(
  "IndianPines"
  "PaviaU"
  "Houston"
)

for dataset in "${DATASETS[@]}"; do
  echo "Running paper setting on ${dataset}"
  python main.py --dataset "${dataset}" "${COMMON_ARGS[@]}"
done
