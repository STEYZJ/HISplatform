#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p var/bin var/logs

MINIO_BIN="$ROOT/var/bin/minio"
if [ -x "$MINIO_BIN" ]; then
  echo "MinIO already present: $($MINIO_BIN --version | head -1)"
  exit 0
fi

URLS=(
  "https://dl.minio.org.cn/server/minio/release/linux-amd64/minio"
  "https://dl.min.io/server/minio/release/linux-amd64/minio"
)
for url in "${URLS[@]}"; do
  echo "Downloading $url"
  if curl -L --fail --retry 2 -o "$MINIO_BIN" "$url"; then
    chmod +x "$MINIO_BIN"
    echo "Installed: $($MINIO_BIN --version | head -1)"
    exit 0
  fi
done
rm -f "$MINIO_BIN"
echo "Could not download MinIO. Install manually to var/bin/minio or set HISPLATFORM_STORAGE_BACKEND=local." >&2
exit 1
