"""Minimal .env loader — no external dependencies.

Reads simple assignments from a ``.env`` file into ``os.environ`` WITHOUT
overriding already-set variables (real environment wins over the file).

Search order when no explicit path is given:
1. ``.env`` in the current working directory;
2. ``.env`` in the repository root (the directory containing ``src/``).
"""

from __future__ import annotations

import os
from pathlib import Path


def _repo_root() -> Path:
    # .../Lindoma/src/lindoma/core/env.py -> .../Lindoma
    return Path(__file__).resolve().parents[3]


def load_env_file(path: str | Path | None = None) -> Path | None:
    """Load a ``.env`` file into ``os.environ``.

    Returns the path of the file that was loaded, or ``None`` if no
    candidate exists. Quoted values have their surrounding quotes stripped;
    blank lines and ``#`` comments are ignored.
    """
    candidates: list[Path] = []
    if path is not None:
        candidates.append(Path(path))
    candidates.append(Path.cwd() / ".env")
    candidates.append(_repo_root() / ".env")

    for candidate in candidates:
        if not candidate.is_file():
            continue
        for raw_line in candidate.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value
        return candidate
    return None


def get_secret(name: str) -> str:
    """Read a required secret from the environment / .env.

    Raises ``RuntimeError`` with a pointer to ``.env.example`` if missing.
    """
    load_env_file()
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} is not set. Copy .env.example to .env and fill it in "
            f"(see README — 'Twitch credentials')."
        )
    return value