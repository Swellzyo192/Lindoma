"""Жизненный цикл Twitch-токена: refresh при истечении/401, не более ОДНОЙ
попытки на вызов. Значения токенов в логи не попадают (контракт приватности)."""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .env import resolve_twitch_env

KEY_REFRESH = "LINDOMA_TWITCH_REFRESH_TOKEN"
KEY_EXPIRES = "LINDOMA_TWITCH_EXPIRES_AT"
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
_LOCK = threading.Lock()


@dataclass
class AuthResult:
    ok: bool
    token: str | None = None
    client_id: str | None = None
    status: str = "ok"  # "ok" | "reauth_required" | "missing"
    error: str | None = None


def _write_env_merge(path: Path, updates: dict[str, str]) -> None:
    """Атомарная merge-запись: посторонние ключи и порядок строк целы."""
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = existing.splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else None
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in updates.items():
        if key not in seen:
            out.append(f"{key}={val}")
    part = path.with_suffix(".part")
    part.write_text("\n".join(out) + "\n", encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(part, path)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


def get_valid_token(
    env_path: Path | None = None,
    *,
    post: Callable[[dict], dict] | None = None,
    validate: Callable[[str], bool] | None = None,
    now: Callable[[], float] | None = None,
) -> AuthResult:
    """Валидный токен или статус reauth_required/missing. Без исключений наружу."""
    clock = now or time.time
    res = resolve_twitch_env(env_path)
    if res.source not in ("primary", "legacy") or not res.token:
        return AuthResult(False, status="missing")
    token = res.token
    refresh = (res.env.get(KEY_REFRESH) or "").strip()
    try:
        expires = float(res.env.get(KEY_EXPIRES) or 0)
    except ValueError:
        expires = 0.0
    expired = bool(expires) and clock() >= expires
    if not expired and validate is not None:
        try:
            expired = not validate(token)
        except Exception:  # noqa: BLE001 — 401/сеть => считаем протухшим
            expired = True
    if not expired:
        return AuthResult(True, token=token, client_id=res.client_id)
    if not refresh or post is None:
        return AuthResult(False, status="reauth_required", error="refresh не возможен")
    with _LOCK:
        res2 = resolve_twitch_env(env_path)
        try:
            exp2 = float(res2.env.get(KEY_EXPIRES) or 0)
        except ValueError:
            exp2 = 0.0
        if not (exp2 and clock() >= exp2):
            return AuthResult(True, token=res2.token, client_id=res2.client_id)
        try:
            resp = post({
                "grant_type": "refresh_token",
                "refresh_token": (res2.env.get(KEY_REFRESH) or "").strip(),
                "client_id": res2.client_id,
            })
        except Exception as exc:  # noqa: BLE001 — статус вместо исключения
            return AuthResult(False, status="reauth_required", error=str(exc))
        new_access = resp.get("access_token")
        new_refresh = resp.get("refresh_token") or refresh
        if not new_access:
            return AuthResult(False, status="reauth_required", error="нет access_token")
        expires_in = float(resp.get("expires_in") or 3600)
        _write_env_merge(res2.path, {
            "LINDOMA_TWITCH_TOKEN": new_access,
            KEY_REFRESH: new_refresh,
            KEY_EXPIRES: str(int(clock() + expires_in)),
        })
    return AuthResult(True, token=new_access, client_id=res2.client_id)