"""Twitch sign-in as a separate process, for the console and for the window.

Two flows give the same result, a validated token pair in the profile storage:

- ``device``: the user types a code on twitch.tv/activate; works without a local port;
- ``browser``: the user confirms on the Twitch page, which returns to Lindoma.

Tokens are never printed. ``--gui`` switches stdout to JSON lines:
    {"type": "device_code", "code": "...", "url": "...", "expires_in": 1800}
    {"type": "polling", "message": "..."}
    {"type": "browser", "url": "..."}
    {"type": "success", "login": "..."}
    {"type": "error", "code": "...", "message": "..."}

Exit codes: 0 - success; 1 - error; 130 - Ctrl-C.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import webbrowser
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard

import aiohttp
import httpx

from lindoma.core.privacy import require_network

from . import twitch_credentials as credential_store
from . import twitch_pkce
from .env import _parse_env, _read_env_dict, read_private_env_text, resolve_twitch_env
from .twitch_auth import RefreshRejected, SignInError, SignInFailure, profile_write_lock

if TYPE_CHECKING:
    from twitchio.types_.responses import DeviceCodeFlowResponse

_VT = "LINDOMA_TWITCH_"
SCOPES = [twitch_pkce.SCOPE]
ACTIVATE_URL = "https://www.twitch.tv/activate"
_CODE_SECONDS = 1800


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


def resolve_client_id(cli_value: str | None = None, saved: str | None = None) -> str:
    """Return the Twitch application to sign in with; Lindoma's own one by default."""
    configured = cli_value or os.environ.get(vt_key("CLIENT_ID")) or saved or ""
    return configured.strip() or twitch_pkce.PROJECT_CLIENT_ID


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


_FAILURES = {
    SignInFailure.CLIENT_INVALID: "Twitch не принял Client ID. Проверь приложение: "
    "https://dev.twitch.tv/console/apps",
    SignInFailure.NETWORK: "Нет связи с Twitch. Попробуй позже.",
    SignInFailure.OFFLINE: "Сеть отключена в настройках. Проверьте settings.json.",
    SignInFailure.DENIED: "Вход отклонён на странице Twitch.",
    SignInFailure.EXPIRED: "Timeout — время на вход истекло. Начни вход заново.",
    SignInFailure.REJECTED: "Twitch не подтвердил вход. Старые настройки сохранены.",
    SignInFailure.STORAGE: "Хранилище учётных данных Twitch недоступно. Данные не сохранены.",
    SignInFailure.CALLBACK_UNAVAILABLE: "Адрес для возврата из браузера занят. Войди по коду.",
    SignInFailure.CANCELLED: "Прервано пользователем.",
    SignInFailure.UNEXPECTED: "Настройка Twitch завершилась ошибкой.",
}


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def _fail(code: SignInFailure, *, gui: bool) -> int:
    if gui:
        gui_emit("error", code=code, message=_FAILURES[code])
    else:
        _say(_FAILURES[code])
    return 1


def migrate_legacy_credentials(source: Path, profile: Path, *, assume_yes: bool) -> int:
    """Import an explicitly selected legacy file without rewriting or deleting it."""
    if not credential_store.using_windows():
        _say("Перенос в диспетчер учётных данных доступен только на Windows.")
        return 1
    try:
        if source.is_symlink() or not source.is_file():
            raise OSError("Unusable migration source")
        data = _read_env_dict(source)
        values = {key: data[key] for key in credential_store.STORED_KEYS if data.get(key)}
        if not values.get(credential_store.CLIENT_KEY) or not values.get(
            credential_store.ACCESS_KEY
        ):
            _say("Файл не содержит полной пары Twitch Client ID и access token.")
            return 1
        with profile_write_lock(profile):
            existing = credential_store.read_windows(profile)
            if (
                existing
                and existing != values
                and not _confirm_replacement(assume_yes)("Twitch credentials", "")
            ):
                _say("Данные не изменены.")
                return 1
            credential_store.write_windows(profile, values)
    except (OSError, UnicodeError):
        _say("Не удалось перенести данные Twitch в диспетчер учётных данных.")
        return 1
    print(
        "Данные перенесены в диспетчер учётных данных Windows. Старый файл не изменён.", flush=True
    )
    return 0


def _check_storage(env_path: Path) -> None:
    """Fail before the user spends time on Twitch."""
    try:
        if credential_store.using_windows():
            credential_store.read_windows(env_path)
    except credential_store.CredentialStoreError:
        raise SignInError(SignInFailure.STORAGE) from None


def _show_device_code(flow: DeviceCodeFlowResponse, *, gui: bool) -> None:
    code = flow["user_code"]
    url = flow.get("verification_uri", ACTIVATE_URL)
    if not (
        credential_store.is_twitch_activation_url(url)
        and credential_store.is_twitch_user_code(code)
    ):
        raise SignInError(SignInFailure.REJECTED)
    if gui:
        lifetime = flow.get("expires_in", _CODE_SECONDS)
        gui_emit("device_code", code=code, url=url, expires_in=lifetime)
        gui_emit("polling", message="Ожидание авторизации...")
    else:
        _say(f"Открой в браузере: {url}\nКод: {code}\nЖду подтверждения...")


async def _device_sign_in(client_id: str, *, gui: bool) -> dict[str, object]:
    """Run the Device Code Flow and return the token response."""
    require_network()
    from twitchio import DeviceCodeFlowException, DeviceCodeRejection, HTTPException, Scopes
    from twitchio.authentication.oauth import OAuth

    oauth = OAuth(client_id=client_id, scopes=Scopes(SCOPES))
    try:
        try:
            flow = await oauth.device_code_flow()
        except HTTPException as exc:
            refused = exc.status < HTTPStatus.INTERNAL_SERVER_ERROR
            code = SignInFailure.CLIENT_INVALID if refused else SignInFailure.NETWORK
            raise SignInError(code) from None
        _show_device_code(flow, gui=gui)
        async with asyncio.timeout(flow.get("expires_in", _CODE_SECONDS)):
            response = await oauth.device_code_authorization(
                device_code=flow["device_code"], interval=flow.get("interval", 5)
            )
        return dict(response)
    except TimeoutError:
        raise SignInError(SignInFailure.EXPIRED) from None
    except aiohttp.ClientError:
        raise SignInError(SignInFailure.NETWORK) from None
    except DeviceCodeFlowException as exc:
        # Twitch can end the code a little before our own clock does.
        expired = exc.reason is DeviceCodeRejection.INVALID_DEVICE_CODE
        code = SignInFailure.EXPIRED if expired else SignInFailure.REJECTED
        raise SignInError(code) from None
    except (HTTPException, KeyError, TypeError, ValueError):
        # TwitchIO raises ValueError for refusals it does not know, such as access_denied.
        raise SignInError(SignInFailure.REJECTED) from None
    finally:
        await oauth.close()


def _is_token(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and value != "" and not any(c.isspace() for c in value)


async def _confirm(client_id: str, response: dict[str, object]) -> dict[str, str]:
    """Return the values to save once Twitch confirms the application, user and scope."""
    require_network()
    from twitchio import HTTPException
    from twitchio.authentication.oauth import OAuth

    access, refresh = response.get("access_token"), response.get("refresh_token")
    lifetime = response.get("expires_in")
    if not (
        _is_token(access) and _is_token(refresh) and isinstance(lifetime, int) and lifetime > 0
    ):
        raise SignInError(SignInFailure.REJECTED)
    oauth = OAuth(client_id=client_id)
    try:
        account = await oauth.validate_token(access)
    except (HTTPException, KeyError, ValueError):
        raise SignInError(SignInFailure.REJECTED) from None
    except (aiohttp.ClientError, TimeoutError):
        raise SignInError(SignInFailure.NETWORK) from None
    finally:
        await oauth.close()
    if (
        not account.user_id
        or not _is_token(account.login)
        or account.client_id != client_id
        or not set(SCOPES).issubset(account.scopes)
    ):
        raise SignInError(SignInFailure.REJECTED)
    return {
        credential_store.CLIENT_KEY: client_id,
        credential_store.ACCESS_KEY: access,
        credential_store.REFRESH_KEY: refresh,
        credential_store.EXPIRES_KEY: str(int(time.time() + lifetime)),
        credential_store.LOGIN_KEY: account.login,
    }


def _save(env_path: Path, updates: dict[str, str], *, assume_yes: bool) -> bool:
    """Store the sign-in; ``False`` when the user keeps the old one."""
    with profile_write_lock(env_path):
        use_vault = credential_store.using_windows()
        existing = "" if use_vault else read_private_env_text(env_path)
        saved = credential_store.read_windows(env_path) if use_vault else _parse_env(existing)
        changed = any(saved.get(key) and saved[key] != value for key, value in updates.items())
        if changed and not _confirm_replacement(assume_yes)("Twitch credentials", ""):
            return False
        if use_vault:
            credential_store.write_windows(env_path, updates)
        else:
            write_env_atomic(env_path, existing, updates, confirm=lambda *_: True)
    return True


def _browser_sign_in(client_id: str, *, gui: bool) -> dict[str, object]:
    def open_url(url: str) -> None:
        if gui:
            gui_emit("browser", url=url)
        else:
            _say(f"Подтверди вход в браузере: {url}")
            webbrowser.open(url)

    try:
        return twitch_pkce.sign_in(client_id, open_url)
    except RefreshRejected:
        raise SignInError(SignInFailure.REJECTED) from None
    except (httpx.HTTPError, ValueError):
        raise SignInError(SignInFailure.NETWORK) from None


async def _finish(
    client_id: str, response: dict[str, object], *, env_path: Path, assume_yes: bool, gui: bool
) -> int:
    try:
        values = await _confirm(client_id, response)
        if not _save(env_path, values, assume_yes=assume_yes or gui):
            _say("Старые настройки Twitch сохранены.")
            return 1
    except SignInError as exc:
        return _fail(exc.code, gui=gui)
    except (OSError, UnicodeError):
        return _fail(SignInFailure.STORAGE, gui=gui)
    if gui:
        gui_emit("success", login=values[credential_store.LOGIN_KEY])
    else:
        _say("Готово: учётные данные сохранены.")
    return 0


def _setup_network(env_path: Path) -> None:
    try:
        require_network()
        require_network(env_path.parent / "config" / "settings.json")
        require_network(env_path.parent / "settings.json")
    except PermissionError:
        raise SignInError(SignInFailure.OFFLINE) from None


async def run_setup(
    client_id: str, *, env_path: Path, assume_yes: bool = False, gui: bool = False
) -> int:
    """Sign in with a code typed on twitch.tv/activate."""
    try:
        _setup_network(env_path)
        _check_storage(env_path)
        response = await _device_sign_in(client_id, gui=gui)
    except SignInError as exc:
        return _fail(exc.code, gui=gui)
    return await _finish(client_id, response, env_path=env_path, assume_yes=assume_yes, gui=gui)


def run_browser_setup(client_id: str, *, env_path: Path, assume_yes: bool, gui: bool) -> int:
    """Sign in on the Twitch page that returns to Lindoma by itself."""
    try:
        _setup_network(env_path)
        _check_storage(env_path)
        response = _browser_sign_in(client_id, gui=gui)
    except SignInError as exc:
        return _fail(exc.code, gui=gui)
    return asyncio.run(
        _finish(client_id, response, env_path=env_path, assume_yes=assume_yes, gui=gui)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Вход в Twitch по коду или через браузер. Секреты не выводятся. "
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
    parser.add_argument(
        "--flow",
        choices=("device", "browser"),
        default="device",
        help="device: код на twitch.tv/activate; browser: вход на странице Twitch",
    )
    args = parser.parse_args(argv)

    try:
        env_path = Path(args.env_file) if args.env_file else default_env_path()
        if args.migrate_legacy:
            return migrate_legacy_credentials(args.migrate_legacy, env_path, assume_yes=args.yes)
        saved = resolve_twitch_env(env_path)
    except (OSError, UnicodeError):
        return _fail(SignInFailure.STORAGE, gui=args.gui)
    assume_yes: bool = args.yes
    gui: bool = args.gui
    try:
        if args.flow == "browser":
            app = args.client_id or twitch_pkce.PROJECT_CLIENT_ID
            return run_browser_setup(app, env_path=env_path, assume_yes=assume_yes, gui=gui)
        saved_app: str | None = saved.client_id
        app = resolve_client_id(args.client_id, saved_app)
        return asyncio.run(run_setup(app, env_path=env_path, assume_yes=assume_yes, gui=gui))
    except KeyboardInterrupt:
        _fail(SignInFailure.CANCELLED, gui=args.gui)
        return 130
    except Exception:
        # The text of an OAuth exception can quote the response.
        return _fail(SignInFailure.UNEXPECTED, gui=args.gui)


if __name__ == "__main__":
    raise SystemExit(main())
