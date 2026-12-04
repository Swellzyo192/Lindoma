# ============================================
# VoxForge — Docker multi-stage build
# ============================================

# ── Stage 1: Build ──────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /build

# Install build deps
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc g++ git && \
    rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY src/ voxforge/

# Install deps (cached layer)
RUN pip install --no-cache-dir --prefix=/install -e .

# ── Stage 2: Runtime ────────────────────────
FROM python:3.12-slim AS runtime

# Runtime deps: alsa for audio, libgl1 for optional PyQt
RUN apt-get update && apt-get install -y --no-install-recommends \
        alsa-utils \
        libgl1 \
        libxkbcommon0 \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Create non-root user
RUN useradd -m -s /bin/bash voxforge

# Config dir
RUN mkdir -p /etc/voxforge /var/lib/voxforge
RUN chown -R voxforge:voxforge /etc/voxforge /var/lib/voxforge

WORKDIR /home/voxforge

# Default env
ENV VOXFORGE_PORT=8080 \
    VOXFORGE_HOST=0.0.0.0 \
    VOXFORGE_LOG_LEVEL=info \
    VOXFORGE_CONFIG_DIR=/etc/voxforge \
    VOXFORGE_DATA_DIR=/var/lib/voxforge \
    PYTHONUNBUFFERED=1

# Healthcheck
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:${VOXFORGE_PORT}/api/health')" || exit 1

# Switch to non-root
USER voxforge

# Expose API
EXPOSE ${VOXFORGE_PORT}

# Run the server
CMD ["python", "-m", "voxforge.core.server"]
