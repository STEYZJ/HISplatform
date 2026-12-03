#!/usr/bin/env bash
# Queue the augmented unified CSPT baseline on GPU 0 after the current job.
# The actual protocol lives in run_cspt_unified_patch13_gpu0.sh:
#   reference_protocol split (Mamba_test counts), fresh random split seed per
#   repetition, fixed model seed 49, evaluation batch = training batch = 200.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

RUN_ID="${RUN_ID:-cspt_unified_patch13_fixed_mamba_protocol_g0}"
LOG_FILE="${LOG_FILE:-${ROOT}/logs/${RUN_ID}_pl_g0.log}"
GPU_ID="${CUDA_VISIBLE_DEVICES_CSPT:-0}"
WAIT_MEMORY_MIB="${WAIT_MEMORY_MIB:-1000}"
WAIT_SECONDS="${WAIT_SECONDS:-300}"

mkdir -p "$(dirname "${LOG_FILE}")"

if [[ -f /home/lzj/miniconda3/etc/profile.d/conda.sh ]]; then
  source /home/lzj/miniconda3/etc/profile.d/conda.sh
  conda activate Mamba_test
fi

{
  echo "$(date '+%F %T') queue CSPT augmented unified baseline on GPU${GPU_ID} (fixed model code)"
  echo "RUN_ID=${RUN_ID}"
  echo "WAIT_MEMORY_MIB=${WAIT_MEMORY_MIB}"
  echo "datasets=PaviaU WHU-Hi-LongKou"
} >> "${LOG_FILE}"

while true; do
  used="$(nvidia-smi --query-gpu=memory.used --id="${GPU_ID}" --format=csv,noheader,nounits | tr -dc '0-9')"
  util="$(nvidia-smi --query-gpu=utilization.gpu --id="${GPU_ID}" --format=csv,noheader,nounits | tr -dc '0-9')"
  used="${used:-999999}"
  util="${util:-999}"
  echo "$(date '+%F %T') gpu${GPU_ID}: memory=${used}MiB util=${util}%" >> "${LOG_FILE}"
  if (( used < WAIT_MEMORY_MIB )); then
    break
  fi
  sleep "${WAIT_SECONDS}"
done

export RUN_ID
export CUDA_VISIBLE_DEVICES_CSPT="${GPU_ID}"
export EPOCHS_CSPT="${EPOCHS_CSPT:-500}"
export RUNS_CSPT="${RUNS_CSPT:-10}"
export MODEL_SEED_CSPT="${MODEL_SEED_CSPT:-49}"
export SPLIT_SEED_MODE_CSPT="${SPLIT_SEED_MODE_CSPT:-random}"
export SELECTION_MODE_CSPT="${SELECTION_MODE_CSPT:-auto}"
export PATCH_SIZE_CSPT="${PATCH_SIZE_CSPT:-13}"
export EVAL_BATCH_CSPT="${EVAL_BATCH_CSPT:-200}"
export AUGMENT_CSPT=1
export PYTHONUNBUFFERED=1
export PYTHON_BIN="${PYTHON_BIN:-/home/lzj/miniconda3/envs/Mamba_test/bin/python}"

{
  echo "$(date '+%F %T') start CSPT augmented unified baseline"
  echo "EPOCHS_CSPT=${EPOCHS_CSPT} RUNS_CSPT=${RUNS_CSPT} MODEL_SEED_CSPT=${MODEL_SEED_CSPT} SPLIT_SEED_MODE_CSPT=${SPLIT_SEED_MODE_CSPT} EVAL_BATCH_CSPT=${EVAL_BATCH_CSPT}"
} >> "${LOG_FILE}"

bash "${ROOT}/scripts/run_cspt_unified_patch13_gpu0.sh" PaviaU WHU-Hi-LongKou >> "${LOG_FILE}" 2>&1

echo "$(date '+%F %T') done" >> "${LOG_FILE}"
