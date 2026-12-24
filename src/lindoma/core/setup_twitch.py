"""Interactive Twitch credential setup via the Device Code Flow.

Step 3 (B4) needs a Twitch user access token. Instead of manual token
pasting, this script uses the Device Code Flow built into twitchio 3.3.2
(`OAuth.device_code_flow` / `OAuth.device_code_authorization`):

  1. resolves the Client ID (--client-id, LINDOMA_TWITCH_CLIENT_ID, or one
     interactive prompt);
  2. requests a device code from Twitch and prints the activation URL plus
     the user code;
  3. polls until the user clicks "Authorize" in the browser (twitchio polls
     internally; we only add an overall timeout);
  4. validates the new credentials;
  5. atomically saves the credential set and reports success.

The access token is NEVER printed to stdout or logs.

Usage:
    python -m lindoma.core.setup_twitch [--client-id ID] [--yes] [--gui]

``--gui`` switches stdout to machine-readable JSON lines (one per event):
    {"type": "device_code", "code": "...", "url": "..."}
    {"type": "polling", "message": "..."}
    {"type": "success"}
    {"type": "error", "message": "..."}
Without the flag the output stays human-readable (CLI).

Exit codes: 0 — success; 1 — error (bad Client ID, denied, expired); 130 — Ctrl-C.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from . import twitch_credentials as credential_store
from .env import _parse_env, _read_env_dict, read_private_env_text, resolve_twitch_env

_VT = "LINDOMA_TWITCH_"
SCOPES = ["user:read:chat"]


def default_env_path() -> Path:
    """Where to write without --env-file: path from resolver/current paths, lazy."""
    from lindoma.user_paths import current

    if credential_store.using_windows():
        return current().env_file
    return resolve_twitch_env().path or current().env_file


def write_env_atomic(
    path: Path, existing: str, updates: dict[str, str], *, confirm
) -> tuple[list[str], list[str]]:
    """Merge and replace the file without publishing a partial write."""
    from lindoma.core.twitch_auth import write_private_env

    new_text, replaced, kept = merge_env_text(existing, updates, confirm=confirm)
    write_private_env(path, new_text)
    return replaced, kept


def vt_key(suffix: str) -> str:
    """Build a Lindoma env-var name at runtime (redaction-proof)."""
    return _VT + suffix


def gui_emit(kind: str, **fields) -> None:
    """Use ASCII JSON so the UTF-8 GUI can read it even on Windows ACP pipes."""
    print(json.dumps({"type": kind, **fields}), flush=True)


def resolve_client_id(cli_value: str | None = None) -> str:
    """Client ID from CLI, environment/.env, or a single interactive prompt."""
    client_id = (cli_value or os.environ.get(vt_key("CLIENT_ID"), "") or "").strip()
    if client_id:
        return client_id
    if not sys.stdin.isatty():
        raise SystemExit(
            f"{vt_key('CLIENT_ID')} is not set and stdin is not a terminal.\n"
            "Pass --client-id <id> or set it in .env / environment.\n"
            "Register an app at https://dev.twitch.tv/console/apps (name it Lindoma)."
        )
    client_id = input("Twitch Client ID (dev.twitch.tv/console/apps): ").strip()
    if not client_id:
        raise SystemExit("Empty Client ID — aborting.")
    return client_id


def merge_env_text(
    existing: str,
    updates: dict[str, str],
    *,
    confirm,
) -> tuple[str, list[str], list[str]]:
    """Merge ``updates`` into .env content, preserving comments/other keys.

    ``confirm(key, old_value) -> bool`` decides whether an existing non-empty
    and different value may be replaced. Returns (new_text, replaced, kept).
    """
    lines = existing.splitlines() if existing else []
    replaced: list[str] = []
    kept: list[str] = []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        is_assignment = bool(stripped) and not stripped.startswith("#") and "=" in stripped
        key = stripped.split("=", 1)[0].strip() if is_assignment else None
        if key in updates:
            if key in seen:
                continue
            seen.add(key)
            old = stripped.split("=", 1)[1].strip()
            if old and old != updates[key] and not confirm(key, old):
                kept.append(key)
                out.append(line)
            else:
                replaced.append(key)
                out.append(f"{key}={updates[key]}")
            continue
        out.append(line)
    for key in updates:
        if key not in seen:
            replaced.append(key)
            out.append(f"{key}={updates[key]}")
    text = "\n".join(out)
    if text and not text.endswith("\n"):
        text += "\n"
    return text, sorted(replaced), sorted(kept)


def _confirm_replacement(assume_yes: bool):
    def confirm(key: str, old: str) -> bool:
        if assume_yes:
            return True
        if not sys.stdin.isatty():
            print(
                f"    {key} already set — keeping the old value (non-interactive mode).", flush=True
            )
            return False
        answer = input(f"    {key} is already set — replace? [y/N]: ").strip().lower()
        return answer in {"y", "yes", "д", "да"}

    return confirm


def _error(gui: bool, message: str) -> int:
    if gui:
        gui_emit("error", message=message)
    else:
        print(message, flush=True)
    return 1


def migrate_legacy_credentials(source: Path, profile: Path, *, assume_yes: bool) -> int:
    """Import an explicitly selected legacy file without rewriting or deleting it."""
    from .twitch_auth import profile_write_lock

    if not credential_store.using_windows():
        return _error(False, "Перенос в диспетчер учётных данных доступен только на Windows.")
    try:
        # Migration never follows an indirect file or uses one from an
        # implicit search path. All unrelated settings are excluded.
        if source.is_symlink() or not source.is_file():
            raise OSError("Unusable migration source")
        data = _read_env_dict(source)
        values = {key: data[key] for key in credential_store.STORED_KEYS if data.get(key)}
        if not values.get(credential_store.CLIENT_KEY) or not values.get(
            credential_store.ACCESS_KEY
        ):
            return _error(False, "Файл не содержит полной пары Twitch Client ID и access token.")
        with profile_write_lock(profile):
            existing = credential_store.read_windows(profile)
            if (
                existing
                and existing != values
                and not _confirm_replacement(assume_yes)("Twitch credentials", "")
            ):
                return _error(False, "Данные не изменены.")
            credential_store.write_windows(profile, values)
    except (OSError, UnicodeError):
        return _error(False, "Не удалось перенести данные Twitch в диспетчер учётных данных.")
    print(
        "Данные перенесены в диспетчер учётных данных Windows. Старый файл не изменён.", flush=True
    )
    return 0


async def run_setup(
    client_id: str, *, env_path: Path, assume_yes: bool = False, gui: bool = False
) -> int:
    from .twitch_auth import profile_write_lock
    from twitchio import DeviceCodeFlowException, Scopes
    from twitchio.authentication.oauth import OAuth

    try:
        if credential_store.using_windows():
            credential_store.read_windows(env_path)
    except credential_store.CredentialStoreError:
        return _error(gui, "Диспетчер учётных данных Windows недоступен. Данные не сохранены.")

    oauth = OAuth(client_id=client_id, scopes=Scopes(SCOPES))
    try:
        if not gui:
            print("[1/4] Запрашиваю device-код у Twitch...", flush=True)
        try:
            flow = await oauth.device_code_flow()
        except Exception as exc:  # noqa: BLE001 - CLI script, print a clear error
            if gui:
                gui_emit("error", message=f"Не удалось получить device-код: {type(exc).__name__}")
            else:
                print(f"    Не удалось получить device-код: {type(exc).__name__}", flush=True)
                print(
                    "    Проверь Client ID: приложение должно быть зарегистрировано на "
                    "https://dev.twitch.tv/console/apps",
                    flush=True,
                )
            return 1

        uri = (
            flow.get("verification_uri_complete")
            or flow.get("verification_uri")
            or "https://www.twitch.tv/activate"
        )
        if not isinstance(uri, str) or not credential_store.is_twitch_activation_url(uri):
            return _error(gui, "Twitch вернул неподдерживаемый адрес активации.")
        code = flow.get("user_code")
        if not isinstance(code, str) or not credential_store.is_twitch_user_code(code):
            return _error(gui, "Twitch вернул неподдерживаемый код активации.")
        try:
            interval = max(1, int(flow.get("interval", 5)))
            expires_in = int(flow.get("expires_in", 1800))
            if expires_in <= 0:
                raise ValueError("Invalid OAuth response")
        except (TypeError, ValueError):
            return _error(gui, "Twitch вернул неподдерживаемый срок активации.")
        if gui:
            gui_emit("device_code", code=code, url=uri)
        else:
            print()
            print(f"    Открой в браузере: {uri}", flush=True)
            print(
                f"    Или зайди на https://www.twitch.tv/activate и введи код: {code}", flush=True
            )
            print("    Жми «Authorize» — скрипт проверит и сохранит учётные данные.", flush=True)
            print("    (Токен на экран не выводится.)", flush=True)
            print(flush=True)
            print(
                f"[2/4] Жду подтверждения (код живёт ~{expires_in} c)...",
                flush=True,
            )

        timeout = expires_in + 30
        if gui:
            gui_emit("polling", message="Ожидание авторизации...")
        try:
            resp = await asyncio.wait_for(
                oauth.device_code_authorization(device_code=flow["device_code"], interval=interval),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            if gui:
                gui_emit("error", message="Timeout — код больше не действует.")
            else:
                print(
                    "    Время истекло — код больше не действует. Запусти скрипт заново.",
                    flush=True,
                )
            return 1
        except (DeviceCodeFlowException, ValueError) as exc:
            # twitchio 3.3.2 bug: denial messages outside its enum
            # (access_denied / expired_token / slow_down) surface as ValueError.
            if gui:
                gui_emit("error", message=f"Twitch отклонил авторизацию: {type(exc).__name__}")
            else:
                print(f"    Twitch отклонил авторизацию: {type(exc).__name__}", flush=True)
                print("    Если нажал «Отказ» или код истёк — запусти скрипт заново.", flush=True)
            return 1

        try:
            access = resp["access_token"]
            refresh = resp["refresh_token"]
            lifetime = int(resp["expires_in"])
            if (
                not all(
                    isinstance(value, str) and value and not any(c.isspace() for c in value)
                    for value in (client_id, access, refresh)
                )
                or lifetime <= 0
            ):
                raise ValueError("Invalid OAuth response")
            payload = await oauth.validate_token(access)
            if (
                not payload.user_id
                or payload.client_id != client_id
                or not set(SCOPES).issubset({str(scope) for scope in payload.scopes})
            ):
                raise ValueError("Unexpected Twitch application, user or scopes")
        except Exception:  # noqa: BLE001 - never echo response data
            message = "Не удалось проверить новые данные Twitch. Старые настройки сохранены."
            if gui:
                gui_emit("error", message=message)
            else:
                print(message, flush=True)
            return 1
        updates = {
            vt_key("CLIENT_ID"): client_id,
            vt_key("TOKEN"): access,
            vt_key("REFRESH_TOKEN"): refresh,
            vt_key("EXPIRES_AT"): str(int(time.time() + lifetime)),
        }
        try:
            with profile_write_lock(env_path):
                use_vault = credential_store.using_windows()
                existing = "" if use_vault else read_private_env_text(env_path)
                current_values = (
                    credential_store.read_windows(env_path) if use_vault else _parse_env(existing)
                )
                if any(
                    current_values.get(k) and current_values[k] != v for k, v in updates.items()
                ) and not _confirm_replacement(assume_yes or gui)("Twitch credentials", ""):
                    print("Старые настройки Twitch сохранены.", flush=True)
                    return 1
                if use_vault:
                    credential_store.write_windows(env_path, updates)
                else:
                    write_env_atomic(env_path, existing, updates, confirm=lambda *_: True)
        except (OSError, UnicodeError):
            message = "Не удалось сохранить настройки Twitch в выбранном хранилище."
            if gui:
                gui_emit("error", message=message)
            else:
                print(message, flush=True)
            return 1
        if gui:
            gui_emit("success")
        if not gui:
            print(
                "    Готово: учётные данные сохранены.",
                flush=True,
            )
            print(flush=True)
            print(
                "Можно запускать срез: python scripts/test_twitch_slice.py --channel <name>",
                flush=True,
            )
        return 0
    finally:
        try:
            await oauth.close()
        except Exception:
            pass  # The outcome of validation/storage is already known.


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Настройка Twitch-кредов через Device Code Flow. Секреты не выводятся. "
            "Windows: диспетчер учётных данных. POSIX: приватный .env."
        )
    )
    parser.add_argument(
        "--client-id",
        default=None,
        help="Client ID приложения Twitch (или LINDOMA_TWITCH_CLIENT_ID)",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="заменять существующие значения в выбранном хранилище без вопросов",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="machine-readable JSON lines в stdout (для кнопки в Simple Mode)",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="путь профиля (.env на POSIX; идентификатор хранилища на Windows)",
    )
    parser.add_argument(
        "--migrate-legacy",
        type=Path,
        metavar="OLD_ENV",
        help="явно импортировать старый файл в хранилище Windows, не меняя его",
    )
    args = parser.parse_args(argv)

    try:
        env_path = Path(args.env_file) if args.env_file else default_env_path()
        if args.migrate_legacy:
            if args.gui:
                return _error(True, "Импорт подписки Twitch запускается в консоли.")
            return migrate_legacy_credentials(args.migrate_legacy, env_path, assume_yes=args.yes)
        saved = resolve_twitch_env(env_path)
        client_id = resolve_client_id(
            args.client_id or os.environ.get(vt_key("CLIENT_ID")) or saved.client_id
        )
    except (OSError, UnicodeError):
        return _error(args.gui, "Не удалось прочитать хранилище Twitch.")
    except SystemExit:
        if args.gui:
            gui_emit("error", message="LINDOMA_TWITCH_CLIENT_ID не задан")
            return 1
        raise
    try:
        return asyncio.run(
            run_setup(client_id, env_path=env_path, assume_yes=args.yes, gui=args.gui)
        )
    except KeyboardInterrupt:
        if args.gui:
            gui_emit("error", message="Прервано пользователем")
        else:
            print("\nПрервано пользователем.", flush=True)
        return 130
    except Exception:  # noqa: BLE001 - never echo an auth exception or response
        return _error(args.gui, "Настройка Twitch завершилась ошибкой.")


if __name__ == "__main__":
    raise SystemExit(main())
