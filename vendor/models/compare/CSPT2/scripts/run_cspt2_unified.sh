#!/usr/bin/env bash
# Queue runner for the CSPT2 unified protocol (Mamba_test reference split).
#
# Usage:
#   RUN_ID=cspt2_unified_patch13_20261026 CUDA_VISIBLE_DEVICES_CSPT=0 \
#     bash scripts/run_cspt2_unified.sh Botswana KSC
#   RUN_ID=... CUDA_VISIBLE_DEVICES_CSPT=1 bash scripts/run_cspt2_unified.sh WHU-Hi-LongKou PaviaU
#
# Environment overrides:
#   RUN_ID              result directory name (default: cspt2_unified_patch13_20261026)
#   EPOCHS              default 500
#   RUNS                default 10
#   BATCH_SIZE          default 200
#   CUDA_VISIBLE_DEVICES_CSPT  GPU index (default 0)
#   SAVE_SPLIT_CSPT     set to 1 to persist split.npz per run
#   EXTRA_ARGS_CSPT2    extra CLI args (e.g. --overwrite)
set -euo pipefail

DATASETS=("$@")
if [ ${#DATASETS[@]} -eq 0 ]; then
  DATASETS=(Botswana PaviaU KSC WHU-Hi-LongKou)
fi

CONDA_SH=/home/lzj/miniconda3/etc/profile.d/conda.sh
# shellcheck disable=SC1090
source "${CONDA_SH}"
conda activate Mamba_test

ROOT=/data2/lzj/lab/对比模型/CSPT2
cd "${ROOT}"

RUN_ID=${RUN_ID:-cspt2_unified_patch13_20261026}
EPOCHS=${EPOCHS:-500}
RUNS=${RUNS:-10}
BATCH_SIZE=${BATCH_SIZE:-200}
GPU=${CUDA_VISIBLE_DEVICES_CSPT:-0}
SAVE_SPLIT_FLAG=""
if [ "${SAVE_SPLIT_CSPT:-0}" = "1" ]; then
  SAVE_SPLIT_FLAG="--save-split"
fi
EXTRA_ARGS="${EXTRA_ARGS_CSPT2:-}"

LOG_DIR="${ROOT}/logs"
mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/${RUN_ID}_gpu${GPU}.log"

JOINED=$(IFS=,; echo "${DATASETS[*]}")
export CUDA_VISIBLE_DEVICES="${GPU}"

{
  echo "QUEUE_START $(date '+%Y-%m-%d %H:%M:%S %z') host=$(hostname) gpu=${GPU}"
  echo "datasets=${JOINED} run_id=${RUN_ID} epochs=${EPOCHS} runs=${RUNS} batch=${BATCH_SIZE}"
  python train.py \
    --datasets "${JOINED}" \
    --run-id "${RUN_ID}" \
    --epochs "${EPOCHS}" \
    --runs "${RUNS}" \
    --batch-size "${BATCH_SIZE}" \
    --augment \
    --model-seed 49 \
    --split-seed-mode random \
    --selection-mode auto \
    ${SAVE_SPLIT_FLAG} \
    ${EXTRA_ARGS}
  echo "QUEUE_DONE $(date '+%Y-%m-%d %H:%M:%S %z')"
} 2>&1 | tee -a "${LOG_FILE}"
