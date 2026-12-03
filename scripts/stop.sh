#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for name in api; do
  PID_FILE="$ROOT/var/${name}.pid"
  if [ -f "$PID_FILE" ]; then
    PID="$(cat "$PID_FILE")"
    if kill -0 "$PID" 2>/dev/null; then
      kill "$PID" || true
      echo "Stopped $name (pid $PID)"
    fi
    rm -f "$PID_FILE"
  fi
done
"$ROOT/scripts/stop_minio.sh"
