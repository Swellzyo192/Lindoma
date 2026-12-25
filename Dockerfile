# Build an ordinary wheel and its dependencies; no editable install crosses
# stages. Keep the base Python/OS identical for binary dependency wheels.
FROM python:3.12-slim AS builder
WORKDIR /build
# Dependencies come first, so a code change does not rebuild them. The headless
# service has no windows and does not need PyQt6 (274 MB).
COPY pyproject.toml ./
RUN python -c "import tomllib; project = tomllib.load(open('pyproject.toml', 'rb'))['project']; print(*(name for name in project['dependencies'] if not name.lower().startswith('pyqt6')), sep='\n')" > requirements.txt \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt
COPY README.md LICENSE ./
COPY src/ src/
RUN python -m pip wheel --no-cache-dir --no-deps --wheel-dir /app .

FROM python:3.12-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends libportaudio2 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin lindoma \
    && install -d -o lindoma -g lindoma /var/lib/lindoma
RUN --mount=type=bind,from=builder,source=/build/requirements.txt,target=/requirements.txt \
    --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index --find-links=/wheels -r /requirements.txt
RUN --mount=type=bind,from=builder,source=/app,target=/app \
    python -m pip install --no-cache-dir --no-index --no-deps /app/*.whl

ENV PYTHONUNBUFFERED=1
USER lindoma
WORKDIR /var/lib/lindoma
HEALTHCHECK --start-period=30s --start-interval=1s --interval=30s --timeout=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5).close()"]
ENTRYPOINT ["python", "-m", "lindoma.cli", "--headless", "--portable", "/var/lib/lindoma"]
CMD ["--host", "127.0.0.1", "--port", "8080"]
