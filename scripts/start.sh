#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
source "$HOME/miniconda3/etc/profile.d/conda.sh"
conda activate hsi-platform

if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

if [ "${HISPLATFORM_MODEL_RUNTIME:-host}" = "docker" ] && ! id -nG | tr ' ' '\n' | grep -qx docker; then
  echo "Docker runtime requested; re-executing platform under 'sg docker' ..."
  exec sg docker -c "cd '$ROOT' && HISPLATFORM_MODEL_RUNTIME=docker '$ROOT/scripts/start.sh'"
fi

if [ "${HISPLATFORM_STORAGE_BACKEND:-minio}" = "minio" ]; then
  "$ROOT/scripts/start_minio.sh"
fi

if [ -d frontend ]; then
  NEED_BUILD=0
  if [ ! -f frontend/dist/index.html ]; then
    NEED_BUILD=1
  elif find frontend/src frontend/pages frontend/components frontend/lib frontend/styles frontend/App.tsx \
    -type f -newer frontend/dist/index.html -print -quit | grep -q .; then
    NEED_BUILD=1
  fi
  if [ "$NEED_BUILD" = "1" ]; then
    echo "Building frontend ..."
    (cd frontend && npm install && npm run build)
  fi
fi

PID_FILE="$ROOT/var/api.pid"
if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "API already running (pid $(cat "$PID_FILE"))"
  exit 0
fi

HOST="${HISPLATFORM_API_HOST:-127.0.0.1}"
PORT="${HISPLATFORM_API_PORT:-8010}"
mkdir -p var/logs
nohup python -m uvicorn hsi_platform.main:app --host "$HOST" --port "$PORT" --no-proxy-headers --no-access-log \
  >>var/logs/api.log 2>&1 &
echo $! >"$PID_FILE"
for _ in $(seq 1 30); do
  if curl -fsS "http://${HOST}:${PORT}/api/health" >/dev/null 2>&1; then
    echo "HISplatform running at http://${HOST}:${PORT}"
    exit 0
  fi
  sleep 1
done
echo "API failed to start; see var/logs/api.log" >&2
tail -30 var/logs/api.log >&2 || true
exit 1
