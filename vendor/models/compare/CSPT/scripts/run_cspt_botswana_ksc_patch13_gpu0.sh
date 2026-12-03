#!/usr/bin/env bash
# Botswana/KSC comparison mode with the paper protocol on 13x13 patches, using
# the same seed convention as the main model (fixed model init, random split
# per repetition) and paper batch size for evaluation.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-/home/lzj/miniconda3/envs/Mamba_test/bin/python}"
DATA_ROOT="${DATA_ROOT:-/data2/lzj/lab/Mamba_test/dataset}"
RUN_ID="${RUN_ID:-cspt_botswana_ksc_patch13_fixed_20261026}"
CUDA_VISIBLE_DEVICES_CSPT="${CUDA_VISIBLE_DEVICES_CSPT:-0}"
DEVICE="${DEVICE:-cuda}"

EPOCHS_CSPT="${EPOCHS_CSPT:-200}"
RUNS_CSPT="${RUNS_CSPT:-10}"
BATCH_CSPT="${BATCH_CSPT:-200}"
EVAL_BATCH_CSPT="${EVAL_BATCH_CSPT:-${BATCH_CSPT}}"
WORKERS_CSPT="${WORKERS_CSPT:-0}"
LR_CSPT="${LR_CSPT:-0.0001}"
WEIGHT_DECAY_CSPT="${WEIGHT_DECAY_CSPT:-0.000001}"
DROPOUT_CSPT="${DROPOUT_CSPT:-0.3}"
MODEL_SEED_CSPT="${MODEL_SEED_CSPT:-49}"
SPLIT_SEED_MODE_CSPT="${SPLIT_SEED_MODE_CSPT:-random}"
SELECTION_MODE_CSPT="${SELECTION_MODE_CSPT:-auto}"
PATCH_SIZE_CSPT="${PATCH_SIZE_CSPT:-13}"
AUGMENT_CSPT="${AUGMENT_CSPT:-0}"

DATASETS=("$@")
if [[ ${#DATASETS[@]} -eq 0 ]]; then
  DATASETS=(Botswana KSC)
fi

for dataset in "${DATASETS[@]}"; do
  out="${ROOT}/result/${RUN_ID}/${dataset}/CSPT/artifacts"
  mkdir -p "${out}"
  echo "Running CSPT paper/protocol patch13 (fixed code): dataset=${dataset}, out=${out}"
  augment_args=()
  if [[ "${AUGMENT_CSPT}" == "1" ]]; then
    augment_args=(--augment)
  fi
  (
    cd "${ROOT}"
    CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES_CSPT}" "${PYTHON_BIN}" -u train.py \
      --protocol paper \
      --dataset "${dataset}" \
      --data-root "${DATA_ROOT}" \
      --output-root "${out}" \
      --device "${DEVICE}" \
      --runs "${RUNS_CSPT}" \
      --seed "${MODEL_SEED_CSPT}" \
      --model-seed "${MODEL_SEED_CSPT}" \
      --split-seed-mode "${SPLIT_SEED_MODE_CSPT}" \
      --selection-mode "${SELECTION_MODE_CSPT}" \
      --epochs "${EPOCHS_CSPT}" \
      --batch-size "${BATCH_CSPT}" \
      --eval-batch-size "${EVAL_BATCH_CSPT}" \
      --num-workers "${WORKERS_CSPT}" \
      --lr "${LR_CSPT}" \
      --weight-decay "${WEIGHT_DECAY_CSPT}" \
      --dropout "${DROPOUT_CSPT}" \
      --patch-size "${PATCH_SIZE_CSPT}" \
      --paper-train-count 20 \
      --paper-val-ratio 0.05 \
      "${augment_args[@]}"
  )
done
