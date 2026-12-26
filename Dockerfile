# Build an ordinary wheel and its dependencies; no editable install crosses
# stages. Keep the base Python/OS identical for binary dependency wheels.
FROM python:3.12-slim AS builder
WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends libportaudio2 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin lindoma \
    && install -d -o lindoma -g lindoma /var/lib/lindoma
RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index --find-links=/wheels lindoma

ENV PYTHONUNBUFFERED=1
USER lindoma
WORKDIR /var/lib/lindoma
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5).close()"]
ENTRYPOINT ["python", "-m", "lindoma.cli", "--headless", "--portable", "/var/lib/lindoma"]
CMD ["--host", "127.0.0.1", "--port", "8080"]
