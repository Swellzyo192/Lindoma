# Lindoma — experimental, isolated Docker smoke profile

This is an isolated headless development profile, not a way to run the Windows
desktop overlay, external chat, audio hardware, or a full stream. The API has
no remote authentication: the container listens on its own loopback, Compose
disables external container networking, and it publishes no host port.

Requires Docker Engine 25 or newer.

```bash
docker compose up -d --wait --build
docker compose exec -T lindoma python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5).read().decode())"
docker compose logs lindoma
```

The `lindoma-data` volume holds the portable profile including configuration,
cache, and logs; no project `.env` file is copied into the image. Keep the
image and Compose defaults; don't attach a host network or publish this API.

`docker compose down` stops the service and keeps its volume. Adding `-v`
deletes the volume and its stored data.

Dependencies are cached until `pyproject.toml` changes. To get their newest
versions, run `docker compose build --no-cache`.

The builder produces normal wheels, and runtime installs those wheels without
network access. Runtime is non-root and reports a failed health check when the
HTTP request fails.
