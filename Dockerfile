# ============================================
# Lindoma — Docker multi-stage build
# ============================================

# ── Stage 1: Build ──────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /build

# Install build deps
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc g++ git && \
    rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY src/ lindoma/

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
RUN useradd -m -s /bin/bash lindoma

# Config dir
RUN mkdir -p /etc/lindoma /var/lib/lindoma
RUN chown -R lindoma:lindoma /etc/lindoma /var/lib/lindoma

WORKDIR /home/lindoma

# Default env
ENV LINDOMA_PORT=8080 \
    LINDOMA_HOST=0.0.0.0 \
    LINDOMA_LOG_LEVEL=info \
    LINDOMA_CONFIG_DIR=/etc/lindoma \
    LINDOMA_DATA_DIR=/var/lib/lindoma \
    PYTHONUNBUFFERED=1

# Healthcheck
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:${LINDOMA_PORT}/api/health')" || exit 1

# Switch to non-root
USER lindoma

# Expose API
EXPOSE ${LINDOMA_PORT}

# Run the server
CMD ["python", "-m", "lindoma.core.server"]
