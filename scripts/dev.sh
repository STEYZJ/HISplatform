#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source "$HOME/miniconda3/etc/profile.d/conda.sh"
conda activate hsi-platform

"$ROOT/scripts/start_minio.sh"
if [ -d frontend ]; then
  (cd frontend && npm install)
fi

cleanup() {
  [ -n "${VITE_PID:-}" ] && kill "$VITE_PID" 2>/dev/null || true
}
trap cleanup EXIT

if [ -d frontend/node_modules ]; then
  (cd frontend && npm run dev -- --host 127.0.0.1) &
  VITE_PID=$!
fi

PYTHONPATH=backend python -m uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010 --reload --no-proxy-headers --no-access-log
