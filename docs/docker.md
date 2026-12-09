# Lindoma — Docker Deployment

## Quick Start

```bash
# 1. Copy env and optionally customize
cp .env.example .env

# 2. Build and start
docker compose up -d --build

# 3. Verify
curl http://localhost:8080/api/health
```

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `LINDOMA_PORT` | `8080` | API port |
| `LINDOMA_HOST` | `0.0.0.0` | Bind address |
| `LINDOMA_LOG_LEVEL` | `info` | Log level (debug/info/warning/error) |

## Volumes

| Volume | Purpose |
|--------|---------|
| `lindoma-data` | Voice registry, ratings, cache |
| `lindoma-config` | Settings, log files |

## Commands

```bash
# View logs
docker compose logs -f lindoma

# Stop
docker compose down

# Restart
docker compose restart

# Rebuild
docker compose up -d --build

# Remove volumes
docker compose down -v
```

## Multi-stage Build

- **builder**: installs Python deps from pyproject.toml
- **runtime**: slim image (~150MB), non-root user, healthcheck

## Building Manually

```bash
docker build -t lindoma:latest .
docker run -p 8080:8080 lindoma:latest
```
