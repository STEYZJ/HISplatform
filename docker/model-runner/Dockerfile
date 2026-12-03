FROM nvidia/cuda:11.8.0-cudnn8-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libglib2.0-0 libgl1 libgomp1 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*

# conda-pack tarball of the working host environment (Mamba_test).
# Build it with scripts/build_model_image.sh; the tarball is gitignored.
COPY mamba_test_env.tar.gz /tmp/env.tar.gz
RUN mkdir -p /opt/env \
    && tar -xzf /tmp/env.tar.gz -C /opt/env \
    && /opt/env/bin/conda-unpack \
    && rm -f /tmp/env.tar.gz

ENV PATH=/opt/env/bin:$PATH \
    PYTHONNOUSERSITE=1 \
    MPLBACKEND=Agg \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility

WORKDIR /workspace
CMD ["python", "-c", "import torch; print('hsi-model-runner ready', torch.__version__, torch.cuda.is_available())"]
