#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

MINIO_BIN="${MINIO_BIN:-$ROOT/var/bin/minio}"
DATA_DIR="${HISPLATFORM_MINIO_DATA_DIR:-$HOME/.hsi-platform/minio-data}"
ADDRESS="${HISPLATFORM_MINIO_ADDRESS:-127.0.0.1:9000}"
CONSOLE="${HISPLATFORM_MINIO_CONSOLE:-127.0.0.1:9001}"
PID_FILE="$ROOT/var/minio.pid"
LOG_FILE="$ROOT/var/logs/minio.log"

if [ ! -x "$MINIO_BIN" ]; then
  echo "MinIO binary missing; running scripts/setup_minio.sh"
  "$ROOT/scripts/setup_minio.sh"
fi

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "MinIO already running (pid $(cat "$PID_FILE"))"
  exit 0
fi

mkdir -p "$DATA_DIR" "$(dirname "$LOG_FILE")"
MINIO_ROOT_USER="${HISPLATFORM_MINIO_ACCESS_KEY:-hsiadmin}" \
MINIO_ROOT_PASSWORD="${HISPLATFORM_MINIO_SECRET_KEY:-change-me}" \
nohup "$MINIO_BIN" server "$DATA_DIR" --address "$ADDRESS" --console-address "$CONSOLE" \
  >"$LOG_FILE" 2>&1 &
echo $! >"$PID_FILE"

for _ in $(seq 1 30); do
  if curl -fsS "http://${ADDRESS}/minio/health/live" >/dev/null 2>&1; then
    echo "MinIO ready at http://${ADDRESS} (data: $DATA_DIR)"
    exit 0
  fi
  sleep 1
done
echo "MinIO failed to start; see $LOG_FILE" >&2
tail -20 "$LOG_FILE" >&2 || true
exit 1
