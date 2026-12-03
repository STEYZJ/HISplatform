FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PATH=/opt/env/bin:$PATH \
    LD_LIBRARY_PATH=/opt/env/lib:$LD_LIBRARY_PATH \
    PYTHONNOUSERSITE=1 \
    MPLBACKEND=Agg \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility

# conda-pack tarball of the working host environment (Mamba_test).
# Build it with scripts/build_model_image.sh; the tarball is gitignored.
# We intentionally use a locally available base image so the build works
# without registry access. CUDA user-space libraries come from the conda env;
# the NVIDIA container runtime injects the driver libraries.
COPY mamba_test_env.tar.gz /tmp/env.tar.gz
RUN mkdir -p /opt/env \
    && tar -xzf /tmp/env.tar.gz -C /opt/env \
    && /opt/env/bin/conda-unpack \
    && rm -f /tmp/env.tar.gz \
    && /opt/env/bin/pip install --no-cache-dir timm==0.9.16

WORKDIR /workspace
CMD ["python", "-c", "import torch; print('hsi-model-runner ready', torch.__version__, torch.cuda.is_available())"]
