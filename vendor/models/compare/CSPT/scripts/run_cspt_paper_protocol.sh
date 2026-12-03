#!/usr/bin/env bash
# CP-Transformer paper protocol (15x15, 20 train/class, 5% val) with the fixed
# model code.  Split seeds are drawn randomly per repetition (recorded), model
# initialisation seed is fixed; checkpoint selection uses the validation split
# (paper protocol always defines one).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-/home/lzj/miniconda3/envs/Mamba_test/bin/python}"
DATA_ROOT="${DATA_ROOT:-/data2/lzj/lab/Mamba_test/dataset}"
RUN_ID="${RUN_ID:-cspt_paper_protocol_fixed_20261026}"
DEVICE="${DEVICE:-cuda}"

EPOCHS_CSPT_PAPER="${EPOCHS_CSPT_PAPER:-200}"
RUNS_CSPT_PAPER="${RUNS_CSPT_PAPER:-10}"
BATCH_CSPT_PAPER="${BATCH_CSPT_PAPER:-200}"
EVAL_BATCH_CSPT_PAPER="${EVAL_BATCH_CSPT_PAPER:-${BATCH_CSPT_PAPER}}"
WORKERS_CSPT_PAPER="${WORKERS_CSPT_PAPER:-0}"
LR_CSPT_PAPER="${LR_CSPT_PAPER:-0.0001}"
WEIGHT_DECAY_CSPT_PAPER="${WEIGHT_DECAY_CSPT_PAPER:-0.000001}"
DROPOUT_CSPT_PAPER="${DROPOUT_CSPT_PAPER:-0.3}"
MODEL_SEED_CSPT_PAPER="${MODEL_SEED_CSPT_PAPER:-49}"
SPLIT_SEED_MODE_CSPT_PAPER="${SPLIT_SEED_MODE_CSPT_PAPER:-random}"
SELECTION_MODE_CSPT_PAPER="${SELECTION_MODE_CSPT_PAPER:-auto}"
PATCH_SIZE_CSPT_PAPER="${PATCH_SIZE_CSPT_PAPER:-15}"
AUGMENT_CSPT_PAPER="${AUGMENT_CSPT_PAPER:-0}"

DATASETS=("$@")
if [[ ${#DATASETS[@]} -eq 0 ]]; then
  DATASETS=(Indian_pines Houston KSC Botswana)
fi

for dataset in "${DATASETS[@]}"; do
  out="${ROOT}/result/${RUN_ID}/${dataset}/CSPT/artifacts"
  mkdir -p "${out}"
  echo "Running CSPT paper protocol (fixed code): dataset=${dataset}, out=${out}"
  augment_args=()
  if [[ "${AUGMENT_CSPT_PAPER}" == "1" ]]; then
    augment_args=(--augment)
  fi
  (
    cd "${ROOT}"
    "${PYTHON_BIN}" -u train.py \
      --protocol paper \
      --dataset "${dataset}" \
      --data-root "${DATA_ROOT}" \
      --output-root "${out}" \
      --device "${DEVICE}" \
      --runs "${RUNS_CSPT_PAPER}" \
      --seed "${MODEL_SEED_CSPT_PAPER}" \
      --model-seed "${MODEL_SEED_CSPT_PAPER}" \
      --split-seed-mode "${SPLIT_SEED_MODE_CSPT_PAPER}" \
      --selection-mode "${SELECTION_MODE_CSPT_PAPER}" \
      --epochs "${EPOCHS_CSPT_PAPER}" \
      --batch-size "${BATCH_CSPT_PAPER}" \
      --eval-batch-size "${EVAL_BATCH_CSPT_PAPER}" \
      --num-workers "${WORKERS_CSPT_PAPER}" \
      --lr "${LR_CSPT_PAPER}" \
      --weight-decay "${WEIGHT_DECAY_CSPT_PAPER}" \
      --dropout "${DROPOUT_CSPT_PAPER}" \
      --patch-size "${PATCH_SIZE_CSPT_PAPER}" \
      --paper-train-count 20 \
      --paper-val-ratio 0.05 \
      "${augment_args[@]}"
  )
done
