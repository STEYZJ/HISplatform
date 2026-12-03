#!/usr/bin/env bash
set -euo pipefail

cd /data2/lzj/lab/对比模型/WD-SSMamba

mkdir -p logs
log_file="logs/all_datasets_patch13_gpu0.log"

for ds in PaviaU WHU-Hi-LongKou WHU-Hi-HongHu Houston; do
  echo "==== $(date '+%F %T') :: ${ds} ====" | tee -a "${log_file}"
  CUDA_VISIBLE_DEVICES=0 /home/lzj/miniconda3/envs/SS_Mamba/bin/python train.py \
    --dataset "${ds}" \
    --epochs 250 \
    --runs 10 \
    --device cuda 2>&1 | tee -a "${log_file}"
done
