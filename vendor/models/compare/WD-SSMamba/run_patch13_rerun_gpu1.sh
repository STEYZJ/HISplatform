#!/usr/bin/env bash
set -euo pipefail

cd /data2/lzj/lab/对比模型/WD-SSMamba

LOG_DIR="logs"
OUTPUT_ROOT="outputs_patch13_rerun_gpu1"
LOG_FILE="${LOG_DIR}/patch13_rerun_gpu1.log"

mkdir -p "${LOG_DIR}" "${OUTPUT_ROOT}"

echo "[start] $(date '+%F %T') patch13 rerun on gpu1" | tee -a "${LOG_FILE}"

for ds in PaviaU WHU-Hi-LongKou WHU-Hi-HongHu Houston; do
  if [[ "${ds}" == "Houston" ]]; then
    split_args=(--split official)
    runs=1
  else
    split_args=()
    runs=10
  fi

  echo "==== $(date '+%F %T') :: ${ds} (runs=${runs}, patch=13) ====" | tee -a "${LOG_FILE}"
  CUDA_VISIBLE_DEVICES=1 /home/lzj/miniconda3/envs/SS_Mamba/bin/python train.py \
    --dataset "${ds}" \
    "${split_args[@]}" \
    --epochs 250 \
    --runs "${runs}" \
    --patch-size 13 \
    --device cuda \
    --output-root "${OUTPUT_ROOT}" 2>&1 | tee -a "${LOG_FILE}"
done

echo "[done] $(date '+%F %T') patch13 rerun on gpu1" | tee -a "${LOG_FILE}"
