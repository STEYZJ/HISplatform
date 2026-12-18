#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# If the user was just added to the docker group but the current shell still
# has the old group set, re-exec under sg docker so the build can proceed.
if ! id -nG | tr ' ' '\n' | grep -qx docker; then
  echo "Re-executing under 'sg docker' (current shell has stale groups) ..."
  exec sg docker -c "cd '$ROOT' && '$ROOT/scripts/build_model_image.sh'"
fi

source "$HOME/miniconda3/etc/profile.d/conda.sh"

IMAGE="${HISPLATFORM_DOCKER_IMAGE:-hsi-model-runner:cu118}"
ENV_NAME="${HISPLATFORM_MODEL_ENV:-Mamba_test}"
CONTEXT="$ROOT/deploy/docker/model-runner"
TARBALL="$CONTEXT/mamba_test_env.tar.gz"

"$ROOT/scripts/docker_preflight.sh"
conda activate hsi-platform
python -c "import conda_pack" 2>/dev/null || PYTHONNOUSERSITE=1 python -m pip install -q conda-pack
echo "Packing conda env $ENV_NAME (this can take a few minutes) ..."
conda-pack -n "$ENV_NAME" -o "$TARBALL" --force
echo "Building $IMAGE ..."
docker build -t "$IMAGE" "$CONTEXT"
rm -f "$TARBALL"
echo "Built $IMAGE"
echo "Set HISPLATFORM_MODEL_RUNTIME=docker in .env, then restart the API."
