"""Resolve Twitch OAuth credentials and rotate stored device-flow tokens."""

from __future__ import annotations

import errno
import math
import os
import stat
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from http import HTTPStatus
from pathlib import Path
from typing import Any, cast

import httpx

from lindoma.core.language import tr
from lindoma.core.privacy import require_network
from lindoma.user_paths import current

from . import twitch_credentials as credential_store
from .env import read_private_env_text, resolve_twitch_env

KEY_ACCESS = credential_store.ACCESS_KEY
KEY_REFRESH = credential_store.REFRESH_KEY
KEY_EXPIRES = credential_store.EXPIRES_KEY
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
_VALIDATE_URL = "https://id.twitch.tv/oauth2/validate"
_LOCK = threading.Lock()
_TokenRequest = Callable[[dict[str, str]], dict[str, Any]]
_SOURCES = {"primary", "legacy", "environment", "windows_vault"}


@dataclass
class AuthResult:
    ok: bool
    token: str | None = field(default=None, repr=False)
    client_id: str | None = None
    status: str = "ok"
    error: str | None = None


class RefreshRejected(Exception):
    """Twitch refused to issue a token."""


class SignInFailure(StrEnum):
    """Stable codes for translated texts."""

    CLIENT_INVALID = "client_invalid"
    NETWORK = "network"
    OFFLINE = "offline"
    DENIED = "denied"
    EXPIRED = "expired"
    REJECTED = "rejected"
    STORAGE = "storage"
    CALLBACK_UNAVAILABLE = "callback_unavailable"
    CANCELLED = "cancelled"
    UNEXPECTED = "unexpected"


class SignInError(Exception):
    def __init__(self, code: SignInFailure) -> None:
        super().__init__(code)
        self.code = code


@contextmanager
def profile_write_lock(path: Path):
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

            def acquire():
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            if info.st_uid != os.getuid() or info.st_nlink != 1:
                raise OSError("Unusable Twitch profile lock")

            def acquire():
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
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def request_token(body: dict[str, str]) -> dict[str, Any]:
    """Call the token endpoint; blocks up to ten seconds."""
    require_network()
    response = httpx.post(TOKEN_URL, data=body, timeout=10.0, follow_redirects=False)
    if response.status_code in (400, 401, 403):
        raise RefreshRejected
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Invalid OAuth response")
    return cast("dict[str, Any]", payload)


def write_private_env(path: Path, text: str) -> None:
    """Replace from a user-only temporary file in the same directory."""
    if credential_store.using_windows():
        raise credential_store.CredentialStoreError("Plaintext credential writes disabled")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=".env.lindoma-", suffix=".tmp", dir=path.parent)
    part = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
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
        if key in updates:
            if key not in seen:
                lines.append(f"{key}={updates[key]}")
                seen.add(key)
        else:
            lines.append(line)
    lines.extend(f"{k}={v}" for k, v in updates.items() if k not in seen)
    write_private_env(path, "\n".join(lines) + "\n")


def _expired(env, now) -> bool:
    try:
        expires = float(env.get(KEY_EXPIRES) or 0)
    except (TypeError, ValueError):
        return False
    return math.isfinite(expires) and bool(expires) and now() >= expires


def _raw_token(token: str) -> str:
    return token.strip().removeprefix("oauth:").strip()


def get_valid_token(
    env_path: Path | None = None,
    *,
    post: Callable[[dict], dict] | None = None,
    validate: Callable[[str], bool] | None = None,
    rejected_token: str | None = None,
    now: Callable[[], float] | None = None,
) -> AuthResult:
    """Return usable credentials, refreshing at most once for this attempt."""
    clock = now or time.time
    try:
        res = resolve_twitch_env(env_path)
    except (OSError, UnicodeError):
        return AuthResult(
            ok=False,
            status="config_error",
            error=tr("Не удалось прочитать хранилище Twitch", "Could not read the Twitch storage"),
        )
    if res.source not in _SOURCES or not res.token or not res.client_id:
        return AuthResult(ok=False, status="missing")
    token: str = _raw_token(cast("str", res.token))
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
                return AuthResult(
                    ok=False,
                    status="temporary",
                    error=tr(
                        "Проверка Twitch временно недоступна",
                        "The Twitch check is temporarily unavailable",
                    ),
                )
    # Re-read under the lock: the rotating token pair may already have been replaced.
    if res.path is None:
        return AuthResult(ok=False, status="reauth_required")
    try:
        with _LOCK, profile_write_lock(res.path):
            try:
                latest = resolve_twitch_env(env_path)
            except (OSError, UnicodeError):
                return AuthResult(
                    ok=False,
                    status="config_error",
                    error=tr(
                        "Не удалось прочитать хранилище Twitch", "Could not read the Twitch storage"
                    ),
                )
            if not latest.token or not latest.client_id or latest.source not in _SOURCES:
                return AuthResult(ok=False, status="missing")
            if (
                _raw_token(latest.token) != token
                and (
                    rejected_token is None or _raw_token(latest.token) != _raw_token(rejected_token)
                )
                and not _expired(latest.env, clock)
            ):
                return AuthResult(True, token=latest.token, client_id=latest.client_id)
            refresh = (latest.env.get(KEY_REFRESH) or "").strip()
            if not refresh or latest.path is None:
                return AuthResult(ok=False, status="reauth_required")
            try:
                payload = cast("_TokenRequest", post or request_token)(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": refresh,
                        "client_id": latest.client_id,
                    }
                )
                access = payload["access_token"]
                rotated = payload["refresh_token"]
                lifetime = float(payload["expires_in"])
                if (
                    not all(
                        isinstance(value, str) and value and not any(c.isspace() for c in value)
                        for value in (access, rotated)
                    )
                    or not math.isfinite(lifetime)
                    or lifetime <= 0
                ):
                    raise ValueError("Invalid OAuth response")
            except RefreshRejected:
                # An older process or a credential manager may already have replaced this
                # single-use token.
                current = resolve_twitch_env(env_path)
                if (
                    current.source in _SOURCES
                    and current.token
                    and current.client_id
                    and _raw_token(current.token) != _raw_token(latest.token)
                    and not _expired(current.env, clock)
                ):
                    return AuthResult(True, token=current.token, client_id=current.client_id)
                return AuthResult(ok=False, status="reauth_required")
            except (httpx.HTTPError, OSError, TypeError, ValueError, KeyError, RuntimeError):
                return AuthResult(
                    ok=False,
                    status="temporary",
                    error=tr(
                        "Обновление Twitch временно недоступно",
                        "The Twitch renewal is temporarily unavailable",
                    ),
                )
            try:
                updates = {
                    KEY_ACCESS: access,
                    KEY_REFRESH: rotated,
                    KEY_EXPIRES: str(int(clock() + lifetime)),
                }
                if latest.source == "windows_vault":
                    credential_store.write_windows(
                        latest.path,
                        {
                            **latest.env,
                            **updates,
                            credential_store.CLIENT_KEY: latest.client_id,
                        },
                    )
                else:
                    _write_env_merge(latest.path, updates)
            except (OSError, UnicodeError):
                return AuthResult(
                    ok=False,
                    status="config_error",
                    error=tr(
                        "Не удалось сохранить данные Twitch", "Could not save the Twitch data"
                    ),
                )
    except TimeoutError:
        return AuthResult(
            ok=False,
            status="temporary",
            error=tr("Хранилище Twitch временно занято", "The Twitch storage is busy"),
        )
    except (OSError, UnicodeError):
        return AuthResult(
            ok=False,
            status="config_error",
            error=tr("Не удалось открыть хранилище Twitch", "Could not open the Twitch storage"),
        )
    return AuthResult(True, token=access, client_id=latest.client_id)


def _is_accepted(token: str) -> bool:
    require_network()
    headers = {"Authorization": f"OAuth {_raw_token(token)}"}
    response = httpx.get(_VALIDATE_URL, headers=headers, timeout=10.0)
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        return False
    response.raise_for_status()
    return True


def verify_sign_in() -> AuthResult:
    """Ask Twitch about the saved sign-in, renewing it if needed. Blocks on the network."""
    return get_valid_token(validate=_is_accepted)


def sign_out() -> str:
    """Forget the saved sign-in and return the source that is still active, if any.

    ``missing`` means signed out. Environment variables and an old ``.env`` belong to the
    user and stay. Access granted on twitch.tv is not revoked.
    """
    profile = current().env_file
    with _LOCK, profile_write_lock(profile):
        if credential_store.using_windows():
            credential_store.delete_windows(profile)
        else:
            lines = read_private_env_text(profile).splitlines()
            kept = [
                line
                for line in lines
                if line.partition("=")[0].strip() not in credential_store.STORED_KEYS
            ]
            if kept != lines:
                write_private_env(profile, "".join(f"{line}\n" for line in kept))
    return resolve_twitch_env().source
