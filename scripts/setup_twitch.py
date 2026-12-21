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
  4. writes LINDOMA_TWITCH_CLIENT_ID / LINDOMA_TWITCH_TOKEN into the
     repo .env — existing non-empty values are never overwritten without
     confirmation;
  5. validates the obtained credentials and prints the granted scopes.

The access token is NEVER printed to stdout or logs.

Usage:
    python scripts/setup_twitch.py [--client-id ID] [--yes] [--gui]

``--gui`` switches stdout to machine-readable JSON lines (one per event):
    {"type": "device_code", "code": "...", "url": "..."}
    {"type": "polling", "message": "..."}
    {"type": "success", "token_length": N}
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

from lindoma.core.env import load_env_file

REPO_ROOT = Path(__file__).resolve().parents[1]
_VT = "LINDOMA_TWITCH_"
SCOPES = ["user:read:chat"]


def default_env_path() -> Path:
    """Where to write without --env-file: path from resolver/current paths, lazy."""
    from lindoma.core.env import resolve_twitch_env
    from lindoma.user_paths import current
    return resolve_twitch_env().path or current().env_file


def write_env_atomic(path: Path, existing: str, updates: dict[str, str], *, confirm) -> tuple[list[str], list[str]]:
    """MERGE write atomically: .part -> replace. On error the source is intact, .part removed."""
    new_text, replaced, kept = merge_env_text(existing, updates, confirm=confirm)
    part = path.with_name(path.name + ".part")
    try:
        part.write_text(new_text, encoding="utf-8")
        for attempt in range(5):  # Windows: временные блокировки (Defender/индексатор)
            try:
                os.replace(part, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                import time
                time.sleep(0.05)
    except OSError:
        part.unlink(missing_ok=True)
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return replaced, kept


def vt_key(suffix: str) -> str:
    """Build a Lindoma env-var name at runtime (redaction-proof)."""
    return _VT + suffix


def gui_emit(kind: str, **fields) -> None:
    """Print one machine-readable JSON line for --gui consumers (the GUI)."""
    print(json.dumps({"type": kind, **fields}, ensure_ascii=False), flush=True)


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


async def run_setup(client_id: str, *, env_path: Path, assume_yes: bool = False, gui: bool = False) -> int:
    from twitchio import DeviceCodeFlowException, Scopes
    from twitchio.authentication.oauth import OAuth

    oauth = OAuth(client_id=client_id, scopes=Scopes(SCOPES))
    try:
        if not gui:
            print("[1/4] Запрашиваю device-код у Twitch...", flush=True)
        try:
            flow = await oauth.device_code_flow()
        except Exception as exc:  # noqa: BLE001 - CLI script, print a clear error
            if gui:
                gui_emit("error", message=f"Не удалось получить device-код: {exc}")
            else:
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
        if gui:
            gui_emit("device_code", code=code, url=uri)
        else:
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
        if gui:
            gui_emit("polling", message="Ожидание авторизации...")
        try:
            resp = await asyncio.wait_for(
                oauth.device_code_authorization(
                    device_code=flow["device_code"], interval=interval
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            if gui:
                gui_emit("error", message="Timeout — код больше не действует.")
            else:
                print("    Время истекло — код больше не действует. Запусти скрипт заново.", flush=True)
            return 1
        except (DeviceCodeFlowException, ValueError) as exc:
            # twitchio 3.3.2 bug: denial messages outside its enum
            # (access_denied / expired_token / slow_down) surface as ValueError.
            if gui:
                gui_emit("error", message=f"Twitch отклонил авторизацию: {exc}")
            else:
                print(f"    Twitch отклонил авторизацию: {exc}", flush=True)
                print("    Если нажал «Отказ» или код истёк — запусти скрипт заново.", flush=True)
            return 1

        access = resp["access_token"]  # never print it
        granted = resp.get("scope") or []
        granted_str = ", ".join(granted) if isinstance(granted, list) else str(granted)
        if gui:
            gui_emit("success", token_length=len(access))
        else:
            print(f"[3/4] Токен получен (scope: {granted_str or '?'}). Пишу .env...", flush=True)

        existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
        replaced, kept = write_env_atomic(
            env_path, existing,
            {vt_key("CLIENT_ID"): client_id, vt_key("TOKEN"): access,
             vt_key("REFRESH_TOKEN"): resp.get("refresh_token") or "",
             vt_key("EXPIRES_AT"): str(int(time.time() + int(resp.get("expires_in") or 0)))},
            confirm=_confirm_replacement(assume_yes or gui),
        )
        if not gui:
            if kept:
                print(f"    Старые значения сохранены для: {', '.join(kept)}", flush=True)
            print(f"    {env_path} — обновлено: {', '.join(replaced) or 'ничего'}", flush=True)
            print("[4/4] Валидирую креды...", flush=True)
        try:
            payload = await oauth.validate_token(access)
        except Exception as exc:  # noqa: BLE001
            if gui:
                gui_emit("error", message=f".env записан, но валидация не прошла: {exc}")
            else:
                print(f"    .env записан, но валидация не прошла: {exc}", flush=True)
            return 1
        if not gui:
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
        help="Client ID приложения Twitch (или LINDOMA_TWITCH_CLIENT_ID)",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="заменять существующие значения в .env без вопросов",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="machine-readable JSON lines в stdout (для кнопки в Simple Mode)",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="путь .env для записи (по умолчанию — путь из резолвера)",
    )
    args = parser.parse_args(argv)

    env_path = Path(args.env_file) if args.env_file else default_env_path()
    load_env_file(env_path)  # выбранный файл -> os.environ (реальное окружение приоритетнее)

    try:
        client_id = resolve_client_id(args.client_id)
    except SystemExit:
        if args.gui:
            gui_emit("error", message="LINDOMA_TWITCH_CLIENT_ID не задан")
            return 1
        raise
    try:
        return asyncio.run(run_setup(client_id, env_path=env_path, assume_yes=args.yes, gui=args.gui))
    except KeyboardInterrupt:
        if args.gui:
            gui_emit("error", message="Прервано пользователем")
        else:
            print("\nПрервано пользователем.", flush=True)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())