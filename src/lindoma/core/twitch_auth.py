"""Resolve Twitch OAuth credentials and rotate stored device-flow tokens."""
from __future__ import annotations

import asyncio
import errno
import json
import math
import os
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable, Generator, Mapping
from typing import SupportsFloat, SupportsIndex, TypeGuard, cast

import httpx

from . import twitch_credentials as credential_store
from .env import read_private_env_text, resolve_twitch_env

KEY_ACCESS = credential_store.ACCESS_KEY
KEY_REFRESH = credential_store.REFRESH_KEY
KEY_EXPIRES = credential_store.EXPIRES_KEY
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
_LOCK = threading.Lock()
_SOURCES = {"primary", "legacy", "environment", "windows_vault"}


@dataclass
class AuthResult:
    ok: bool
    token: str | None = field(default=None, repr=False)
    client_id: str | None = None
    status: str = "ok"
    error: str | None = None


class RefreshRejected(Exception):
    """Twitch refused to renew these credentials."""


@contextmanager
def profile_write_lock(path: Path) -> Generator[None, None, None]:
    """Serialize device-flow writes across processes, without storing any secret.

    Keep the lock file: unlinking it would let newcomers lock a different inode.
    The kernel releases an abandoned lock when a writer exits.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = path.with_name(path.name + ".twitch.lock")
    fd = os.open(name, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Unusable Twitch profile lock")
        if os.name == "nt":
            import msvcrt
            def acquire() -> None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            if info.st_uid != os.getuid() or info.st_nlink != 1:
                raise OSError("Unusable Twitch profile lock")
            def acquire() -> None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deadline = time.monotonic() + 15
        while True:
            try:
                acquire()
                break
            except OSError as err:
                if err.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("Twitch profile is busy") from None
                time.sleep(.05)
        yield
    finally:
        os.close(fd)


async def _refresh_request(body: dict[str, str]) -> dict[str, object]:
    async with asyncio.timeout(10.0):
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10.0) as client:
            async with client.stream("POST", TOKEN_URL, data=body,
                                     headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code in (400, 401, 403):
                    raise RefreshRejected()
                response.raise_for_status()
                if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError("Invalid OAuth response")
                raw = bytearray()
                async for part in response.aiter_raw(chunk_size=4096):
                    if len(raw) + len(part) > 32768:
                        raise ValueError("Invalid OAuth response")
                    raw.extend(part)
    try:
        payload: object = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("Invalid OAuth response") from None
    if not isinstance(payload, dict) or str(payload.get("token_type", "")).lower() != "bearer":
        raise ValueError("Invalid OAuth response")
    return cast(dict[str, object], payload)


def _post_refresh(body: dict[str, str]) -> dict[str, object]:
    from .privacy import require_network
    require_network()
    # Called by the credential worker, never block an event loop or start an
    # un-awaited coroutine within it.
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_refresh_request(body))
    raise RuntimeError("Twitch refresh requires a worker thread")


def write_private_env(path: Path, text: str) -> None:
    """Replace from a user-only temporary file in the same directory."""
    if credential_store.using_windows():
        raise credential_store.CredentialStoreError("Plaintext credential writes disabled")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=".env.lindoma-", suffix=".tmp", dir=path.parent)
    part = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(5):
            try:
                os.replace(part, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        part.unlink(missing_ok=True)


def _write_env_merge(path: Path, updates: dict[str, str]) -> None:
    existing = read_private_env_text(path)
    seen = set()
    lines = []
    for line in existing.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line else None
        if key is not None and key in updates:
            if key not in seen:
                lines.append(f"{key}={updates[key]}")
                seen.add(key)
        else:
            lines.append(line)
    lines.extend(f"{k}={v}" for k, v in updates.items() if k not in seen)
    write_private_env(path, "\n".join(lines) + "\n")


def _expired(env: Mapping[str, str], now: Callable[[], float]) -> bool:
    try:
        expires = float(env.get(KEY_EXPIRES) or 0)
    except (TypeError, ValueError):
        return False
    return math.isfinite(expires) and bool(expires) and now() >= expires


def _raw_token(token: str) -> str:
    return token.strip().removeprefix("oauth:").strip()


def _token_value(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value) and not any(c.isspace() for c in value)


def get_valid_token(
    env_path: Path | None = None,
    *,
    post: Callable[[dict[str, str]], Mapping[str, object]] | None = None,
    validate: Callable[[str], bool] | None = None,
    rejected_token: str | None = None,
    now: Callable[[], float] | None = None,
) -> AuthResult:
    """Return usable credentials, refreshing at most once for this attempt."""
    clock = now or time.time
    try:
        res = resolve_twitch_env(env_path)
    except (OSError, UnicodeError):
        return AuthResult(False, status="config_error", error="Не удалось прочитать хранилище Twitch")
    if res.source not in _SOURCES or not res.token or not res.client_id:
        return AuthResult(False, status="missing")
    token = _raw_token(res.token)
    rejected = rejected_token is not None and _raw_token(rejected_token) == token
    if not rejected and not _expired(res.env, clock):
        if validate is None:
            return AuthResult(True, token=res.token, client_id=res.client_id)
        try:
            if validate(res.token):
                return AuthResult(True, token=res.token, client_id=res.client_id)
        except Exception as exc:
            status = getattr(exc, "status", None)
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
            if status != 401:
                return AuthResult(False, status="temporary", error="Проверка Twitch временно недоступна")
    # Re-read after acquiring the lock: another connection may already have
    # replaced the rejected/expired pair. Keep the rotating token serialized.
    if res.path is None:
        return AuthResult(False, status="reauth_required")
    try:
        with _LOCK, profile_write_lock(res.path):
            try:
                latest = resolve_twitch_env(env_path)
            except (OSError, UnicodeError):
                return AuthResult(False, status="config_error", error="Не удалось прочитать хранилище Twitch")
            if not latest.token or not latest.client_id or latest.source not in _SOURCES:
                return AuthResult(False, status="missing")
            if (_raw_token(latest.token) != token and
                    (rejected_token is None or _raw_token(latest.token) != _raw_token(rejected_token))
                    and not _expired(latest.env, clock)):
                return AuthResult(True, token=latest.token, client_id=latest.client_id)
            refresh = (latest.env.get(KEY_REFRESH) or "").strip()
            if not refresh or latest.path is None:
                return AuthResult(False, status="reauth_required")
            try:
                payload = (post or _post_refresh)({
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                    "client_id": latest.client_id,
                })
                access = payload["access_token"]
                rotated = payload["refresh_token"]
                lifetime = float(cast(str | SupportsFloat | SupportsIndex, payload["expires_in"]))
                if (not _token_value(access) or not _token_value(rotated)
                        or not math.isfinite(lifetime) or lifetime <= 0):
                    raise ValueError("Invalid OAuth response")
            except RefreshRejected:
                # A non-cooperating older process or external credential manager
                # might already have replaced this single-use token.
                current = resolve_twitch_env(env_path)
                if (current.source in _SOURCES and current.token and current.client_id
                        and _raw_token(current.token) != _raw_token(latest.token)
                        and not _expired(current.env, clock)):
                    return AuthResult(True, token=current.token, client_id=current.client_id)
                return AuthResult(False, status="reauth_required")
            except (httpx.HTTPError, OSError, TypeError, ValueError, KeyError, RuntimeError):
                return AuthResult(False, status="temporary", error="Обновление Twitch временно недоступно")
            try:
                updates = {
                    KEY_ACCESS: access,
                    KEY_REFRESH: rotated,
                    KEY_EXPIRES: str(int(clock() + lifetime)),
                }
                if latest.source == "windows_vault":
                    credential_store.write_windows(latest.path, {
                        **latest.env, **updates, credential_store.CLIENT_KEY: latest.client_id,
                    })
                else:
                    _write_env_merge(latest.path, updates)
            except (OSError, UnicodeError):
                return AuthResult(False, status="config_error", error="Не удалось сохранить данные Twitch")
    except TimeoutError:
        return AuthResult(False, status="temporary", error="Хранилище Twitch временно занято")
    except (OSError, UnicodeError):
        return AuthResult(False, status="config_error", error="Не удалось открыть хранилище Twitch")
    return AuthResult(True, token=access, client_id=latest.client_id)
