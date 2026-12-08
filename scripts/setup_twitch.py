"""Interactive Twitch credential setup via the Device Code Flow.

Step 3 (B4) needs a Twitch user access token. Instead of manual token
pasting, this script uses the Device Code Flow built into twitchio 3.3.2
(`OAuth.device_code_flow` / `OAuth.device_code_authorization`):

  1. resolves the Client ID (--client-id, VOXFORGE_TWITCH_CLIENT_ID, or one
     interactive prompt);
  2. requests a device code from Twitch and prints the activation URL plus
     the user code;
  3. polls until the user clicks "Authorize" in the browser (twitchio polls
     internally; we only add an overall timeout);
  4. writes VOXFORGE_TWITCH_CLIENT_ID / VOXFORGE_TWITCH_TOKEN into the
     repo .env — existing non-empty values are never overwritten without
     confirmation;
  5. validates the obtained credentials and prints the granted scopes.

The access token is NEVER printed to stdout or logs.

Usage:
    python scripts/setup_twitch.py [--client-id ID] [--yes]

Exit codes: 0 — success; 1 — error (bad Client ID, denied, expired); 130 — Ctrl-C.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from voxforge.core.env import load_env_file

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = REPO_ROOT / ".env"
_VT = "VOXFORGE_TWITCH_"
SCOPES = ["user:read:chat"]


def vt_key(suffix: str) -> str:
    """Build a VoxForge env-var name at runtime (redaction-proof)."""
    return _VT + suffix


def resolve_client_id(cli_value: str | None = None) -> str:
    """Client ID from CLI, environment/.env, or a single interactive prompt."""
    client_id = (cli_value or os.environ.get(vt_key("CLIENT_ID"), "") or "").strip()
    if client_id:
        return client_id
    if not sys.stdin.isatty():
        raise SystemExit(
            f"{vt_key('CLIENT_ID')} is not set and stdin is not a terminal.\n"
            "Pass --client-id <id> or set it in .env / environment.\n"
            "Register an app at https://dev.twitch.tv/console/apps (name it VoxForge)."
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
        if key in updates and key not in seen:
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
            print(f"    {key} already set — keeping the old value (non-interactive mode).", flush=True)
            return False
        answer = input(f"    {key} is already set — replace? [y/N]: ").strip().lower()
        return answer in {"y", "yes", "д", "да"}
    return confirm


async def run_setup(client_id: str, *, assume_yes: bool = False) -> int:
    from twitchio import DeviceCodeFlowException, Scopes
    from twitchio.authentication.oauth import OAuth

    oauth = OAuth(client_id=client_id, scopes=Scopes(SCOPES))
    try:
        print("[1/4] Запрашиваю device-код у Twitch...", flush=True)
        try:
            flow = await oauth.device_code_flow()
        except Exception as exc:  # noqa: BLE001 — CLI-скрипт, выводим внятную ошибку
            print(f"    Не удалось получить device-код: {exc}", flush=True)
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
        code = flow["user_code"]
        print()
        print(f"    Открой в браузере: {uri}", flush=True)
        print(f"    Или зайди на https://www.twitch.tv/activate и введи код: {code}", flush=True)
        print("    Жми «Authorize» — скрипт сам заберёт токен и запишет .env.", flush=True)
        print("    (Токен на экран не выводится.)", flush=True)
        print(flush=True)
        print(
            f"[2/4] Жду подтверждения (код живёт ~{flow.get('expires_in', '?')} c)...",
            flush=True,
        )

        interval = int(flow.get("interval", 5))
        timeout = int(flow.get("expires_in", 1800)) + 30
        try:
            resp = await asyncio.wait_for(
                oauth.device_code_authorization(
                    device_code=flow["device_code"], interval=interval
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            print("    Время истекло — код больше не действует. Запусти скрипт заново.", flush=True)
            return 1
        except (DeviceCodeFlowException, ValueError) as exc:
            # twitchio 3.3.2 баг: сообщения отказа вне его enum
            # (access_denied / expired_token / slow_down) падают как ValueError.
            print(f"    Twitch отклонил авторизацию: {exc}", flush=True)
            print("    Если нажал «Отказ» или код истёк — запусти скрипт заново.", flush=True)
            return 1

        access = resp["access_token"]  # никогда не печатаем
        granted = resp.get("scope") or []
        granted_str = ", ".join(granted) if isinstance(granted, list) else str(granted)
        print(f"[3/4] Токен получен (scope: {granted_str or '?'}). Пишу .env...", flush=True)

        existing = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
        new_text, replaced, kept = merge_env_text(
            existing,
            {vt_key("CLIENT_ID"): client_id, vt_key("TOKEN"): access},
            confirm=_confirm_replacement(assume_yes),
        )
        ENV_PATH.write_text(new_text, encoding="utf-8")
        try:
            os.chmod(ENV_PATH, 0o600)
        except OSError:
            pass
        if kept:
            print(f"    Старые значения сохранены для: {', '.join(kept)}", flush=True)
        print(f"    {ENV_PATH} — обновлено: {', '.join(replaced) or 'ничего'}", flush=True)

        print("[4/4] Валидирую креды...", flush=True)
        try:
            payload = await oauth.validate_token(access)
        except Exception as exc:  # noqa: BLE001
            print(f"    .env записан, но валидация не прошла: {exc}", flush=True)
            return 1
        print(
            f"    готово, scope: {', '.join(payload.scopes) or '?'} | "
            f"аккаунт: {payload.login or '?'}",
            flush=True,
        )
        print(flush=True)
        print(
            "Можно запускать срез: python scripts/test_twitch_slice.py --channel <name>",
            flush=True,
        )
        return 0
    finally:
        await oauth.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Настройка Twitch-кредов через Device Code Flow: пишет .env, "
            "никогда не печатает токен."
        )
    )
    parser.add_argument(
        "--client-id",
        default=None,
        help="Client ID приложения Twitch (или VOXFORGE_TWITCH_CLIENT_ID)",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="заменять существующие значения в .env без вопросов",
    )
    args = parser.parse_args(argv)

    load_env_file()  # репозиторный .env -> os.environ (реальное окружение приоритетнее)

    client_id = resolve_client_id(args.client_id)
    try:
        return asyncio.run(run_setup(client_id, assume_yes=args.yes))
    except KeyboardInterrupt:
        print("\nПрервано пользователем.", flush=True)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())