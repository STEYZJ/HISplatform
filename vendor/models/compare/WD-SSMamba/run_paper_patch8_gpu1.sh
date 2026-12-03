#!/usr/bin/env bash
set -euo pipefail

cd /data2/lzj/lab/对比模型/WD-SSMamba

mkdir -p logs
output_root="outputs_patch8_paper"
log_file="logs/all_datasets_patch8_gpu1.log"
python_bin="/home/lzj/miniconda3/envs/SS_Mamba/bin/python"

run_dataset() {
  local dataset="$1"
  local split_mode="$2"
  local runs="$3"

  echo "==== $(date '+%F %T') :: ${dataset} :: split=${split_mode} :: runs=${runs} :: patch=8 ====" | tee -a "${log_file}"

  CUDA_VISIBLE_DEVICES=1 "${python_bin}" -u train.py \
    --dataset "${dataset}" \
    --split "${split_mode}" \
    --epochs 250 \
    --runs "${runs}" \
    --patch-size 8 \
    --output-root "${output_root}" \
    --device cuda 2>&1 | tee -a "${log_file}"
}

run_dataset "PaviaU" "paper" "10"
run_dataset "WHU-Hi-LongKou" "paper" "10"
run_dataset "WHU-Hi-HongHu" "paper" "10"
run_dataset "Houston" "official" "1"
