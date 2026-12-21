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
            "(see README — 'Twitch credentials')."
        )
    return value


# -- срез 1C: центральный резолвер Twitch .env -------------------------------

TWITCH_KEYS = ("LINDOMA_TWITCH_CLIENT_ID", "LINDOMA_TWITCH_TOKEN")


class ResolveResult:
    """Итог выбора Twitch .env: источник, файл, значения, пробелы, полный dict."""

    __slots__ = ("source", "path", "client_id", "token", "missing_keys", "env")

    def __init__(self, source, path, client_id, token, missing_keys, env):
        self.source = source
        self.path = path
        self.client_id = client_id
        self.token = token
        self.missing_keys = tuple(missing_keys)
        self.env = env


def _read_env_dict(path: Path) -> dict:
    """Низкоуровневый разбор файла в dict БЕЗ записи в os.environ."""
    out: dict = {}
    if not path.is_file():
        return out
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            out[key] = value
    return out


def _filled(env: dict) -> list[str]:
    return [k for k in TWITCH_KEYS if env.get(k, "").strip()]


def resolve_twitch_env(path: Path | None = None) -> ResolveResult:
    """Выбрать Twitch .env: новый файл (current().env_file) либо legacy.

    Обычный режим: новый = ~/.env, legacy = <repo>/.env; пер-файл, без
    слияния ключей. Портативный: только новый файл, legacy запрещён.
    """
    from lindoma.user_paths import current

    new_path = Path(path) if path is not None else current().env_file
    new_env = _read_env_dict(new_path)
    filled_new = _filled(new_env)
    portable = current().portable

    old_env: dict = {}
    old_path: Path | None = None
    if not portable:
        legacy = _repo_root() / ".env"
        if legacy.is_file():
            old_path = legacy
            old_env = _read_env_dict(legacy)

    if len(filled_new) == 2:
        return ResolveResult("primary", new_path,
                             new_env[TWITCH_KEYS[0]], new_env[TWITCH_KEYS[1]], (), new_env)
    if len(filled_new) == 0:
        if old_path is not None and len(_filled(old_env)) == 2:
            return ResolveResult("legacy", old_path,
                                 old_env[TWITCH_KEYS[0]], old_env[TWITCH_KEYS[1]], (), old_env)
        return ResolveResult("missing", None, None, None, TWITCH_KEYS, {})
    # ровно один ключ: incomplete, без fallback и без слияния
    missing = tuple(k for k in TWITCH_KEYS if k not in filled_new)
    return ResolveResult("incomplete", new_path,
                         new_env.get(TWITCH_KEYS[0]) or None,
                         new_env.get(TWITCH_KEYS[1]) or None,
                         missing, new_env)