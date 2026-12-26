# Keep the interpreter and OS identical across stages for binary wheels.
FROM python:3.12-slim AS wheelhouse
WORKDIR /build
# Only the project manifest invalidates these downloads, not src/ or README.
COPY pyproject.toml ./
RUN python -c "import tomllib; print(*tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies'], sep='\n')" > runtime.txt \
    && python -c "import tomllib; print(*tomllib.load(open('pyproject.toml', 'rb'))['build-system']['requires'], sep='\n')" > backend.txt \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels -r runtime.txt \
    && python -m pip wheel --no-cache-dir --wheel-dir /backend-wheels -r backend.txt

FROM wheelhouse AS builder
COPY README.md LICENSE ./
COPY src/ src/
# Build just the application offline, preserving PEP 517 build isolation.
RUN --network=none python -m pip wheel --no-cache-dir --no-index \
    --find-links=/backend-wheels --no-deps --wheel-dir /app .

FROM python:3.12-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends libportaudio2 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin lindoma \
    && install -d -o lindoma -g lindoma /var/lib/lindoma
# Install the dependency layer independently of the application wheel. The
# second install still checks the wheel's Requires-Dist; do not use --no-deps.
RUN --network=none --mount=type=bind,from=wheelhouse,source=/wheels,target=/wheels \
    --mount=type=bind,from=wheelhouse,source=/build/runtime.txt,target=/runtime.txt \
    python -m pip install --no-cache-dir --no-index --find-links=/wheels -r /runtime.txt
RUN --network=none --mount=type=bind,from=builder,source=/app,target=/app \
    python -m pip install --no-cache-dir --no-index /app/*.whl && python -m pip check

ENV PYTHONUNBUFFERED=1
USER lindoma
WORKDIR /var/lib/lindoma
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5).close()"]
ENTRYPOINT ["python", "-m", "lindoma.cli", "--headless", "--portable", "/var/lib/lindoma"]
CMD ["--host", "127.0.0.1", "--port", "8080"]
