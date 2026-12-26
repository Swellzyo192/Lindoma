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

    if _vault_profile(None):
        return current().env_file
    return resolve_twitch_env().path or current().env_file


def _vault_profile(profile) -> bool:
    """The Windows vault manages only the implicit default profile.

    An explicitly selected .env file is always handled as plaintext: its
    bytes stay portable, user-visible and editable outside the app.
    """
    if not credential_store.using_windows():
        return False
    if profile is None:
        return True
    from lindoma.user_paths import current

    try:
        default = current().env_file
    except (AttributeError, OSError):
        return False
    return Path(profile).absolute() == default.absolute()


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


_MESSAGES = {
    "offline": "Автономный режим: сеть отключена.",
    "client_missing": "Не указан Twitch Client ID.",
    "client_invalid": "Twitch не принял Client ID. Проверьте публичный идентификатор приложения.",
    "network": "Нет связи с Twitch. Попробуйте позже.",
    "denied": "Авторизация отклонена пользователем.",
    "expired": "Срок действия кода или токена истёк. Авторизуйтесь снова.",
    "validation": "Не удалось подтвердить токен, приложение или права Twitch.",
    "vault": "Хранилище учётных данных Twitch недоступно.",
    "save": "Не удалось сохранить изменение в профиле Twitch.",
    "environment_override": "Вход задан переменными окружения. Измените их вне приложения.",
    "legacy_profile": "Обнаружен вход из старого файла .env. Управляйте этим файлом отдельно.",
    "not_configured": "Сохранённый вход Twitch не настроен.",
    "invalid_response": "Twitch вернул неподдерживаемый ответ.",
    "cancelled": "Операция отменена.",
    "callback_unavailable": "Локальный адрес возврата недоступен. Выберите вход по коду.",
    "browser_unavailable": "Системный браузер не открылся.",
    "unexpected": "Операция Twitch завершилась ошибкой.",
}


def _fail(gui, code):
    if code not in _MESSAGES:
        code = "unexpected"
    return _error(gui, _MESSAGES[code], code)


def _success(gui, action, source, login="", configured=True):
    if gui:
        gui_emit(
            "success",
            action=action,
            source=source,
            configured=configured,
            verified=action in ("authorize", "verify"),
            login=credential_store.safe_login(login),
        )
    return 0


def _classify(exc, default):
    # Read known protocol markers only; never print exception strings or OAuth objects.
    fields = [getattr(exc, name, None) for name in ("error", "message", "reason")]
    extra = getattr(exc, "extra", None)
    if isinstance(extra, dict):
        fields.extend((extra.get("message"), extra.get("error")))
    fields.append(str(exc)[:512])
    protocol = " ".join(str(item)[:512].lower() for item in fields if item)
    if "slow_down" in protocol:
        return "slow_down"
    if "access_denied" in protocol or "user denied" in protocol:
        return "denied"
    if "expired_token" in protocol or "invalid device code" in protocol:
        return "expired"
    if (
        "invalid_client" in protocol
        or "invalid client" in protocol
        or "invalid_client_id" in protocol
    ):
        return "client_invalid"
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)) or status in (
        429,
        500,
        502,
        503,
        504,
    ):
        return "network"
    if default == "client_invalid" and status not in (400, 401, 403):
        return "network"
    return default


async def _poll_device(oauth, device_code, interval):
    while True:
        try:
            return await oauth.device_code_authorization(device_code=device_code, interval=interval)
        except Exception as exc:
            if _classify(exc, "validation") != "slow_down":
                raise
            interval = min(60, interval + 5)
            await asyncio.sleep(interval)


async def _inspect_token(token, client_id, *, exact_scopes=False):
    """Fixed Twitch endpoint. No redirects, token refresh, cookies or logging of payload."""
    import httpx

    raw = token.removeprefix("oauth:")
    if (
        not raw
        or len(raw) > 4096
        or not raw.isascii()
        or any(ord(c) < 33 or ord(c) > 126 for c in raw)
    ):
        return "validation", ""
    try:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=8) as client:
            async with client.stream(
                "GET",
                "https://id.twitch.tv/oauth2/validate",
                headers={"Authorization": "OAuth " + raw, "Accept-Encoding": "identity"},
            ) as response:
                if response.status_code == 401:
                    return "expired", ""
                if response.status_code in (403, 400):
                    return "validation", ""
                if response.status_code != 200:
                    return "network", ""
                if response.headers.get("content-encoding", "identity") != "identity":
                    return "invalid_response", ""
                buf = bytearray()
                async for part in response.aiter_raw(chunk_size=4096):
                    if len(buf) + len(part) > 32768:
                        return "invalid_response", ""
                    buf.extend(part)
        data = json.loads(buf)
        if not isinstance(data, dict):
            return "invalid_response", ""
        login = credential_store.safe_login(data.get("login"))
        scopes = data.get("scopes")
        if (
            not login
            or data.get("client_id") != client_id
            or not isinstance(data.get("user_id"), str)
            or not data["user_id"].isascii()
            or not data["user_id"].isdigit()
            or not isinstance(scopes, list)
            or not all(s in scopes for s in SCOPES)
            or (exact_scopes and scopes != SCOPES)
        ):
            return "validation", ""
        return "", login
    except (httpx.HTTPError, OSError):
        return "network", ""
    except (ValueError, TypeError):
        return "invalid_response", ""


def _account_action(action, gui, profile, settings_file):
    from lindoma.user_paths import current

    from .env import _repo_root, manual_environment
    from .privacy import offline_enabled
    from .twitch_auth import profile_write_lock, write_private_env

    override = manual_environment()
    paths = current()
    normal_profile = not paths.portable and profile.absolute() == paths.env_file.absolute()
    if action == "logout":
        if override is not None:
            return _fail(gui, "environment_override")
        with profile_write_lock(profile):
            if normal_profile:
                # After forgetting the primary file the legacy pair would become active.
                # Never report signed out or remove another file as a side effect.
                legacy = _repo_root() / ".env"
                if legacy.absolute() != profile.absolute():
                    alt = resolve_twitch_env(legacy)
                    if alt.client_id and alt.token:
                        return _fail(gui, "legacy_profile")
            forgot = False
            if credential_store.using_windows():
                # A truthy outcome means the vault owned this profile: the
                # plaintext file stays untouched. No record (falsy) means the
                # explicit profile is plaintext and its stored keys are stripped.
                forgot = bool(credential_store.delete_windows(profile))
            if not forgot:
                original = read_private_env_text(profile, preserve_format=True)
                bom = "\ufeff" if original.startswith("\ufeff") else ""
                body = original[len(bom) :]
                kept = []
                for line in body.splitlines(keepends=True):
                    key, sep, _ = line.partition("=")
                    if not sep or key.strip() not in credential_store.STORED_KEYS:
                        kept.append(line)
                new = bom + "".join(kept)
                if new != original:
                    write_private_env(profile, new)
        return _success(gui, action, "none", configured=False)
    saved = override or resolve_twitch_env(None if normal_profile else profile)
    configured = bool(saved.client_id and saved.token)
    source = (
        "environment"
        if override is not None
        else "legacy"
        if saved.source == "legacy"
        else "profile"
        if configured
        else "none"
    )
    login = (
        ""
        if override is not None
        else credential_store.safe_login(saved.env.get(credential_store.LOGIN_KEY))
    )
    if action == "status":
        return _success(gui, action, source, login, configured)
    if not configured:
        return _fail(gui, "not_configured")
    if offline_enabled(settings_file):
        return _fail(gui, "offline")
    try:

        async def verify():
            return await asyncio.wait_for(_inspect_token(saved.token, saved.client_id), timeout=12)

        code, login = asyncio.run(verify())
    except TimeoutError:
        return _fail(gui, "network")
    return _fail(gui, code) if code else _success(gui, action, source, login)


def _error(gui: bool, message: str, code="unexpected") -> int:
    if gui:
        gui_emit("error", code=code, message=message)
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
    client_id: str,
    *,
    env_path: Path,
    assume_yes: bool = False,
    gui: bool = False,
    settings_file: Path | None = None,
) -> int:
    import re

    from .privacy import offline_enabled

    if not client_id:
        return _fail(gui, "client_missing")
    if not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", client_id):
        return _fail(gui, "client_invalid")
    if offline_enabled(settings_file):
        return _fail(gui, "offline")
    from twitchio import DeviceCodeFlowException, Scopes
    from twitchio.authentication.oauth import OAuth

    from .twitch_auth import profile_write_lock

    try:
        if _vault_profile(env_path):
            credential_store.read_windows(env_path)
    except credential_store.CredentialStoreError:
        return _fail(gui, "vault")

    oauth = OAuth(client_id=client_id, scopes=Scopes(SCOPES))
    try:
        if not gui:
            print("[1/4] Запрашиваю device-код у Twitch...", flush=True)
        try:
            flow = await asyncio.wait_for(oauth.device_code_flow(), timeout=15)
        except Exception as exc:
            return _fail(gui, _classify(exc, "client_invalid"))
        if (
            not isinstance(flow, dict)
            or not isinstance(flow.get("device_code"), str)
            or not flow["device_code"]
        ):
            return _fail(gui, "invalid_response")

        uri = (
            flow.get("verification_uri_complete")
            or flow.get("verification_uri")
            or "https://www.twitch.tv/activate"
        )
        if not isinstance(uri, str) or not credential_store.is_twitch_activation_url(uri):
            return _fail(gui, "invalid_response")
        code = flow.get("user_code")
        if not isinstance(code, str) or not credential_store.is_twitch_user_code(code):
            return _fail(gui, "invalid_response")
        try:
            interval = max(1, int(flow.get("interval", 5)))
            expires_in = int(flow.get("expires_in", 1800))
            if not 1 <= expires_in <= 3600 or interval > 60:
                raise ValueError("Invalid OAuth response")
        except (TypeError, ValueError):
            return _fail(gui, "invalid_response")
        if gui:
            gui_emit("device_code", code=code, url=uri, expires_in=expires_in)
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

        timeout = expires_in
        if gui:
            gui_emit("polling", message="Ожидание авторизации...")
        try:
            resp = await asyncio.wait_for(
                _poll_device(oauth, flow["device_code"], interval),
                timeout=timeout,
            )
        except TimeoutError:
            return _fail(gui, "expired")
        except (DeviceCodeFlowException, ValueError) as exc:
            return _fail(gui, _classify(exc, "validation"))
        except Exception as exc:
            return _fail(gui, _classify(exc, "network"))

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
            payload = await asyncio.wait_for(oauth.validate_token(access), timeout=12)
            if (
                not payload.user_id
                or payload.client_id != client_id
                or not set(SCOPES).issubset({str(scope) for scope in payload.scopes})
            ):
                raise ValueError("Unexpected Twitch application, user or scopes")
            login = credential_store.safe_login(getattr(payload, "login", None))
        except Exception as exc:
            return _fail(gui, _classify(exc, "validation"))
        return _store_authorized(
            client_id, access, refresh, lifetime, login, env_path, assume_yes, gui
        )
    finally:
        try:
            await oauth.close()
        except Exception:
            pass  # The outcome of validation/storage is already known.


def _store_authorized(client_id, access, refresh, lifetime, login, env_path, assume_yes, gui):
    from .twitch_auth import profile_write_lock

    updates = {
        vt_key("CLIENT_ID"): client_id,
        vt_key("TOKEN"): access,
        vt_key("REFRESH_TOKEN"): refresh,
        vt_key("EXPIRES_AT"): str(int(time.time() + lifetime)),
    }
    if login:
        updates[credential_store.LOGIN_KEY] = login
    try:
        with profile_write_lock(env_path):
            use_vault = _vault_profile(env_path)
            existing = "" if use_vault else read_private_env_text(env_path)
            if not use_vault and not login:
                existing = "".join(
                    line
                    for line in existing.splitlines(keepends=True)
                    if line.partition("=")[0].strip() != credential_store.LOGIN_KEY
                )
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
    except credential_store.CredentialStoreError:
        return _fail(gui, "vault")
    except (OSError, UnicodeError):
        return _fail(gui, "save")
    if gui:
        _success(gui, "authorize", "profile", login)
    if not gui:
        print(
            "    Готово: учётные данные сохранены.",
            flush=True,
        )

    return 0


async def run_pkce(client_id, *, env_path, assume_yes=False, gui=False, settings_file=None):
    from . import twitch_pkce as pkce
    from .privacy import offline_enabled

    if offline_enabled(settings_file):
        return _fail(gui, "offline")
    if not client_id:
        return _fail(gui, "client_missing")

    def publish(url, ttl):
        if gui:
            gui_emit("browser_authorize", url=url, expires_in=ttl)
        else:
            import webbrowser

            if not webbrowser.open(url):
                print("Не удалось открыть браузер. Используйте вход по коду.", flush=True)
                raise pkce.FlowError("browser_unavailable")

    try:
        # Never pass this one-time secret in argv, GUI IPC or logs.
        verifier = pkce.secrets.token_urlsafe(64)
        code = await pkce.wait_for_code(client_id, verifier, publish)
        response = await asyncio.wait_for(pkce.exchange(client_id, code, verifier), 15)

        def usable(value):
            return (
                isinstance(value, str)
                and 1 <= len(value) <= 4096
                and value.isascii()
                and all(32 < ord(c) < 127 for c in value)
            )

        access, refresh, lifetime = (
            response.get("access_token"),
            response.get("refresh_token"),
            response.get("expires_in"),
        )
        if (
            not usable(access)
            or not usable(refresh)
            or type(lifetime) is not int
            or not 1 <= lifetime <= 366 * 86400
        ):
            return _fail(gui, "invalid_response")
        if "scope" in response and response["scope"] != SCOPES:
            return _fail(gui, "validation")
        err, login = await asyncio.wait_for(
            _inspect_token(access, client_id, exact_scopes=True), 12
        )
        if err or not credential_store.safe_login(login):
            return _fail(gui, err or "validation")
        return _store_authorized(
            client_id, access, refresh, lifetime, login, env_path, assume_yes, gui
        )
    except pkce.FlowError as exc:
        return _fail(gui, exc.args[0])
    except TimeoutError:
        return _fail(gui, "network")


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
    parser.add_argument("--settings-file", type=Path, help="Active Lindoma settings.json")
    parser.add_argument(
        "--migrate-legacy",
        type=Path,
        metavar="OLD_ENV",
        help="явно импортировать старый файл в хранилище Windows, не меняя его",
    )
    parser.add_argument(
        "--action", choices=("authorize", "status", "verify", "logout"), default="authorize"
    )
    parser.add_argument(
        "--flow", choices=("device", "pkce"), default="device", help="Способ авторизации Twitch"
    )
    args = parser.parse_args(argv)

    try:
        if args.env_file:
            env_path = Path(args.env_file)
        elif args.action != "authorize":
            from lindoma.user_paths import current

            env_path = current().env_file  # never delete an implicitly discovered legacy profile
        else:
            env_path = default_env_path()
        if args.migrate_legacy:
            if args.gui:
                return _error(True, "Импорт подписки Twitch запускается в консоли.")
            return migrate_legacy_credentials(args.migrate_legacy, env_path, assume_yes=args.yes)
        # Portable BATs (including older ones) pass the bundle's root .env.
        options = {}
        if args.settings_file:
            options["settings_file"] = args.settings_file
        elif args.env_file and env_path.name == ".env":
            candidate = env_path.parent / "config" / "settings.json"
            if candidate.is_file():
                options["settings_file"] = candidate
        if args.action != "authorize":
            try:
                return _account_action(
                    args.action, args.gui, env_path, options.get("settings_file")
                )
            except credential_store.CredentialStoreError:
                return _fail(args.gui, "vault")
            except (OSError, UnicodeError):
                return _fail(args.gui, "save" if args.action == "logout" else "vault")
        from .env import manual_environment

        if args.gui and manual_environment() is not None:
            return _fail(True, "environment_override")
        from .privacy import offline_enabled

        if offline_enabled(options.get("settings_file")):
            return _fail(args.gui, "offline")
        saved = resolve_twitch_env(env_path)
        from .twitch_pkce import PROJECT_CLIENT_ID

        client_id = resolve_client_id(
            args.client_id
            or os.environ.get(vt_key("CLIENT_ID"))
            or saved.client_id
            or PROJECT_CLIENT_ID
        )
    except (OSError, UnicodeError):
        return _fail(args.gui, "vault")
    except SystemExit:
        if args.gui:
            return _fail(True, "client_missing")
        raise
    try:
        authorize = run_pkce if args.flow == "pkce" else run_setup
        return asyncio.run(
            authorize(client_id, env_path=env_path, assume_yes=args.yes, gui=args.gui, **options)
        )
    except KeyboardInterrupt:
        if args.gui:
            _fail(True, "cancelled")
        else:
            print("\nПрервано пользователем.", flush=True)
        return 130
    except Exception:  # noqa: BLE001 - never echo an auth exception or response
        return _error(args.gui, "Настройка Twitch завершилась ошибкой.")


if __name__ == "__main__":
    raise SystemExit(main())
