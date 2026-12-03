#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker executable not found" >&2
  exit 1
fi
if ! id -nG | tr ' ' '\n' | grep -qx docker; then
  echo "Current user is not in the docker group." >&2
  echo "Run: sudo usermod -aG docker $USER   (then log out/in)" >&2
  echo "Or run: sg docker -c \"$0\"" >&2
  echo "Or use a rootless Docker/Apptainer setup." >&2
  exit 2
fi
if ! docker info >/dev/null 2>&1; then
  echo "Cannot talk to the Docker daemon. Check permissions and that dockerd is running." >&2
  exit 3
fi
echo "docker ready: $(docker version --format '{{.Server.Version}}')"
