#!/usr/bin/env bash
# Unified comparison protocol (13x13), split protocol follows the Mamba_test
# main model: common_hsi reference_protocol with a FRESH RANDOM split seed for
# every repetition and one FIXED model-initialisation seed (default 49).
# Evaluation batch equals the training batch (paper: 200) because the SSFA
# attention is computed across the batch dimension.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-/home/lzj/miniconda3/envs/Mamba_test/bin/python}"
DATA_ROOT="${DATA_ROOT:-/data2/lzj/lab/Mamba_test/dataset}"
RUN_ID="${RUN_ID:-cspt_unified_patch13_fixed_mamba_protocol_g0}"
CUDA_VISIBLE_DEVICES_CSPT="${CUDA_VISIBLE_DEVICES_CSPT:-0}"
DEVICE="${DEVICE:-cuda}"

EPOCHS_CSPT="${EPOCHS_CSPT:-500}"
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
SPLIT_MODE_CSPT="${SPLIT_MODE_CSPT:-reference_protocol}"
AUGMENT_CSPT="${AUGMENT_CSPT:-1}"
SAVE_SPLIT_CSPT="${SAVE_SPLIT_CSPT:-0}"

DATASETS=("$@")
if [[ ${#DATASETS[@]} -eq 0 ]]; then
  DATASETS=(Botswana PaviaU KSC WHU-Hi-LongKou)
fi

for dataset in "${DATASETS[@]}"; do
  out="${ROOT}/result/${RUN_ID}/${dataset}/CSPT/artifacts"
  mkdir -p "${out}"
  echo "Running CSPT unified patch13 protocol (Mamba_test split convention): dataset=${dataset}, out=${out}"
  augment_args=()
  if [[ "${AUGMENT_CSPT}" == "1" ]]; then
    augment_args=(--augment)
  fi
  save_split_args=()
  if [[ "${SAVE_SPLIT_CSPT}" == "1" ]]; then
    save_split_args=(--save-split)
  fi
  (
    cd "${ROOT}"
    CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES_CSPT}" "${PYTHON_BIN}" -u train.py \
      --protocol unified \
      --dataset "${dataset}" \
      --split-mode "${SPLIT_MODE_CSPT}" \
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
      "${augment_args[@]}" \
      "${save_split_args[@]}"
  )
done
