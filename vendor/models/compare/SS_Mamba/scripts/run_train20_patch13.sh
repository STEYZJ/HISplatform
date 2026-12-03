#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${DATA_DIR:-/data2/lzj/lab/Mamba_test/dataset}"
TRAIN_NUM="${TRAIN_NUM:-20}"
WINDOW_SIZE="${WINDOW_SIZE:-13}"
VAL_NUM="${VAL_NUM:-0}"
PYTHON_BIN="${PYTHON_BIN:-python}"

export MPLCONFIGDIR="${MPLCONFIGDIR:-/tmp/matplotlib}"
mkdir -p "${MPLCONFIGDIR}"

datasets=(
  "IndianPines"
  "PaviaU"
  "Houston"
)

for dataset in "${datasets[@]}"; do
  echo "Running ${dataset}-${TRAIN_NUM} with patch ${WINDOW_SIZE}x${WINDOW_SIZE}"
  "${PYTHON_BIN}" main.py \
    --dataset "${dataset}" \
    --data_dir "${DATA_DIR}" \
    --train_num "${TRAIN_NUM}" \
    --val_num "${VAL_NUM}" \
    --windowsize "${WINDOW_SIZE}"
done
