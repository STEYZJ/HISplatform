#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PID_FILE="$ROOT/var/minio.pid"
if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE")"
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID" || true
    for _ in $(seq 1 10); do
      kill -0 "$PID" 2>/dev/null || break
      sleep 0.5
    done
    if kill -0 "$PID" 2>/dev/null; then
      kill -9 "$PID" 2>/dev/null || true
    fi
    echo "Stopped MinIO (pid $PID)"
  fi
  rm -f "$PID_FILE"
else
  echo "MinIO is not running"
fi

# A stale PID file may point at a wrapper shell while the real MinIO process
# keeps running. Stop any remaining platform MinIO server explicitly.
pkill -f '[v]ar/bin/minio server' 2>/dev/null || true
