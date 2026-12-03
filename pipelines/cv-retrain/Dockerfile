# M5-13 retraining image for Vertex AI (one L4 GPU). Built by .github/workflows/cv-retrain.yml.
# The build context is the repository root, because the job needs cv-train, cv-eval and the
# .dvc files (the data version). Build by hand with:
#   docker build -f pipelines/cv-retrain/Dockerfile --build-arg GIT_SHA=$(git rev-parse HEAD) .
FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim
# Not an NVIDIA base image, so set what those images set: ask the NVIDIA container runtime for the
# GPU and its driver, and look for the driver where Vertex AI / GKE mounts it (/usr/local/nvidia).
# Without these, PyTorch saw no GPU and the Dec 3, 2026 run trained on the CPU.
ENV NVIDIA_VISIBLE_DEVICES=all NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    LD_LIBRARY_PATH=/usr/local/nvidia/lib64:/usr/local/nvidia/lib
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 DVC_NO_ANALYTICS=1 \
    VIRTUAL_ENV=/app/.venv PATH=/app/.venv/bin:$PATH
WORKDIR /app
RUN uv venv /app/.venv

# Third-party packages: cv-train's lockfile (a superset of cv-eval's), with PyTorch swapped for
# the CUDA 12.6 build of the same versions (the lockfiles pin the CPU build for CI).
COPY pipelines/cv-train/pyproject.toml pipelines/cv-train/uv.lock /build/cv-train/
RUN cd /build/cv-train \
    && uv export --frozen --no-dev --no-emit-project --no-hashes --no-header --no-annotate -o /build/locked.txt \
    && grep -vE '^(torch|torchvision)==' /build/locked.txt > /build/deps.txt \
    && torch=$(grep -oE '^torch==[0-9.]+' /build/locked.txt | head -1) \
    && vision=$(grep -oE '^torchvision==[0-9.]+' /build/locked.txt | head -1) \
    && uv pip install --index-url https://download.pytorch.org/whl/cu126 "$torch" "$vision" \
    && uv pip install --no-deps -r /build/deps.txt \
    && uv pip install "dvc[gs]==3.67.1"

# Our code: training, the FER+ release check, and the retraining job.
COPY pipelines/cv-train/pyproject.toml /build/src/cv-train/
COPY pipelines/cv-train/src /build/src/cv-train/src
COPY pipelines/cv-eval/pyproject.toml /build/src/cv-eval/
COPY pipelines/cv-eval/src /build/src/cv-eval/src
COPY pipelines/cv-retrain/pyproject.toml /build/src/cv-retrain/
COPY pipelines/cv-retrain/src /build/src/cv-retrain/src
RUN uv pip install --no-deps /build/src/cv-train /build/src/cv-eval /build/src/cv-retrain \
    && rm -rf /build
COPY pipelines/cv-retrain/params.yaml pipelines/cv-retrain/recipe.yaml /app/

# The data version: the .dvc files of this commit. The job runs `dvc pull` here (no Git inside).
WORKDIR /app/dvc
COPY .dvc/config .dvc/config
COPY processed-ferplus-v2.dvc processed-affwild2-v1.dvc ./
RUN sed -i 's/\r$//; s/^\[core\]$/[core]\n    no_scm = true/' .dvc/config \
    && grep -q 'no_scm = true' .dvc/config && dvc config core.remote

ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA
WORKDIR /app
ENTRYPOINT ["mirror-cv-retrain", "--params", "/app/params.yaml"]
