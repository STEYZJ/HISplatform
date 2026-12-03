#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source "$HOME/miniconda3/etc/profile.d/conda.sh"

if ! conda env list | awk '{print $1}' | grep -qx "hsi-platform"; then
  echo "Creating conda env hsi-platform from HIS_test ..."
  conda create --clone HIS_test -n hsi-platform -y
fi

conda activate hsi-platform
python -m pip install --upgrade pip
PYTHONNOUSERSITE=1 python -m pip install -e ".[dev]"
python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"

if [ ! -d frontend/node_modules ]; then
  echo "Installing frontend dependencies ..."
  (cd frontend && npm install)
fi

echo "Environment ready. Next: scripts/setup_minio.sh && scripts/ingest_all_datasets.py"
