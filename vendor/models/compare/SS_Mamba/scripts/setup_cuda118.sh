#!/usr/bin/env bash
set -euo pipefail

ENV_NAME="${1:-SS_Mamba}"

PYTHON_BIN="$(conda run -n "${ENV_NAME}" python -c 'import sys; print(sys.executable)')"
ENV_PREFIX="$(dirname "$(dirname "${PYTHON_BIN}")")"

echo "Using env: ${ENV_NAME}"
echo "Python: ${PYTHON_BIN}"
echo "Prefix: ${ENV_PREFIX}"

"${PYTHON_BIN}" -m pip install --no-cache-dir -r "$(dirname "$0")/../requirements-cu118.txt"

conda install -n "${ENV_NAME}" --override-channels -c nvidia/label/cuda-11.8.0 cuda-nvcc=11.8.89 cuda-cudart-dev=11.8.89 -y

export CUDA_HOME="${ENV_PREFIX}"
export PATH="${ENV_PREFIX}/bin:/usr/bin:/bin:${PATH}"

curl -L -o /tmp/causal-conv1d-v1.5.0.post5.tar.gz https://api.github.com/repos/Dao-AILab/causal-conv1d/tarball/v1.5.0.post5
mkdir -p /tmp/causal-conv1d-src
tar -xf /tmp/causal-conv1d-v1.5.0.post5.tar.gz -C /tmp/causal-conv1d-src --strip-components=1

CAUSAL_CONV1D_FORCE_BUILD=TRUE "${PYTHON_BIN}" -m pip install --no-cache-dir --no-build-isolation /tmp/causal-conv1d-src

curl -L -o /tmp/mamba-v2.2.2.tar.gz https://api.github.com/repos/state-spaces/mamba/tarball/v2.2.2
mkdir -p /tmp/mamba-src
tar -xf /tmp/mamba-v2.2.2.tar.gz -C /tmp/mamba-src --strip-components=1

MAMBA_FORCE_BUILD=TRUE "${PYTHON_BIN}" -m pip install --no-cache-dir --no-build-isolation /tmp/mamba-src

"${PYTHON_BIN}" -m pip install --no-cache-dir transformers==4.41.2 tokenizers==0.19.1

echo "Environment setup completed."
