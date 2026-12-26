"""Resolve Twitch credentials without exporting local files to subprocesses."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal, TypeAlias

from . import twitch_credentials as credential_store


def _repo_root() -> Path:
    # .../Lindoma/src/lindoma/core/env.py -> .../Lindoma
    return Path(__file__).resolve().parents[3]


_LOADED_KEYS: set[str] = set()


def load_env_file(path: str | Path | None = None) -> Path | None:
    """Legacy explicit importer. A default call resolves only, with no export."""
    for key in _LOADED_KEYS:
        os.environ.pop(key, None)
    _LOADED_KEYS.clear()
    if path is None:
        return resolve_twitch_env().path
    candidate = Path(path)
    if not candidate.is_file():
        return None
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
            _LOADED_KEYS.add(key)
    return candidate


def get_secret(name: str) -> str:
    """Read a required secret from the environment / .env.

    Raises ``RuntimeError`` with a pointer to ``.env.example`` if missing.
    """
    value = os.environ.get(name, "").strip()
    if not value and name in credential_store.STORED_KEYS:
        value = resolve_twitch_env().env.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} is not configured (see README — 'Twitch credentials')."
        )
    return value


# -- срез 1C: центральный резолвер Twitch .env -------------------------------

TWITCH_KEYS = (credential_store.CLIENT_KEY, credential_store.ACCESS_KEY)


CredentialSource: TypeAlias = Literal["environment", "windows_vault", "primary", "legacy", "missing", "incomplete"]


class ResolveResult:
    """Result of the Twitch .env choice: source, file, values, gaps, full dict."""

    __slots__ = ("source", "path", "client_id", "token", "missing_keys", "env")

    source: CredentialSource
    path: Path | None
    client_id: str | None
    token: str | None
    missing_keys: tuple[str, ...]
    env: dict[str, str]

    def __init__(self, source: CredentialSource, path: Path | None, client_id: str | None,
                 token: str | None, missing_keys: Iterable[str], env: dict[str, str]) -> None:
        self.source = source
        self.path = path
        self.client_id = client_id
        self.token = token
        self.missing_keys = tuple(missing_keys)
        self.env = env


def _parse_env(text: str) -> dict[str, str]:
    out = {}
    for raw_line in text.splitlines():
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


def _read_env_dict(path: Path) -> dict[str, str]:
    """Explicit legacy import; never modifies or propagates the original file."""
    return _parse_env(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def read_private_env_text(path: Path, *, preserve_format: bool = False) -> str:
    """Read an owner-owned POSIX profile, tightening old file modes first."""
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, encoding="utf-8" if preserve_format else "utf-8-sig",
                   newline="" if preserve_format else None) as file:
        info = os.fstat(file.fileno())
        # Atomic renewal can unlink the old inode after open; the descriptor
        # still identifies the same private snapshot. Reject multiple links.
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink not in (0, 1):
            raise OSError("Unsafe Twitch settings file")
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(file.fileno(), 0o600)
        return file.read()


def _filled(env: Mapping[str, str]) -> list[str]:
    return [k for k in TWITCH_KEYS if env.get(k, "").strip()]


def manual_environment() -> ResolveResult | None:
    env = {key: os.environ[key] for key in TWITCH_KEYS
           if key not in _LOADED_KEYS and os.environ.get(key, "").strip()}
    if len(env) == len(TWITCH_KEYS):
        return ResolveResult("environment", None, env[TWITCH_KEYS[0]], env[TWITCH_KEYS[1]], (), env)
    return None


def resolve_twitch_env(path: Path | None = None) -> ResolveResult:
    """Resolve complete manual environment, then platform-specific profile storage.

    Windows consults the vault only. POSIX can read a private legacy file when
    running outside portable mode and the selected profile has no Twitch keys.
    Credential sets never mix across sources.
    """
    from lindoma.user_paths import current

    if path is None:
        # Only settings provided by the caller, not stale values exported from
        # a file by load_env_file(). Never combine credential halves.
        override = manual_environment()
        if override is not None:
            return override
    new_path = Path(path) if path is not None else current().env_file
    if credential_store.using_windows():
        # A Windows profile path identifies the vault target, never a secret
        # file. The legacy file may only be read by explicit migration.
        saved = credential_store.read_windows(new_path)
        if saved:
            return ResolveResult("windows_vault", new_path, saved[TWITCH_KEYS[0]],
                                 saved[TWITCH_KEYS[1]], (), saved)
        return ResolveResult("missing", None, None, None, TWITCH_KEYS, {})
    new_env = _parse_env(read_private_env_text(new_path))
    filled_new = _filled(new_env)
    portable = current().portable

    if len(filled_new) == 2:
        return ResolveResult("primary", new_path,
                             new_env[TWITCH_KEYS[0]], new_env[TWITCH_KEYS[1]], (), new_env)
    if len(filled_new) == 0:
        if path is None and not portable:
            old_path = _repo_root() / ".env"
            old_env = _parse_env(read_private_env_text(old_path))
            if len(_filled(old_env)) == 2:
                return ResolveResult("legacy", old_path,
                                     old_env[TWITCH_KEYS[0]], old_env[TWITCH_KEYS[1]], (), old_env)
        return ResolveResult("missing", None, None, None, TWITCH_KEYS, {})
    # ровно один ключ: incomplete, без fallback и без слияния
    missing = tuple(k for k in TWITCH_KEYS if k not in filled_new)
    return ResolveResult("incomplete", new_path,
                         new_env.get(TWITCH_KEYS[0]) or None,
                         new_env.get(TWITCH_KEYS[1]) or None,
                         missing, new_env)