"""Twitch -> audio vertical slice (step 3, reworked in step 6).

The pipeline now lives in ``voxforge.core.runtime.SimpleModeController``
(chat -> FIFO -> sequential synth->play worker + auto-reconnect); this
script is a thin CLI around it, so there is exactly ONE copy of the logic.

Credentials are read from .env / environment, NEVER hardcoded (see README):
    VOXFORGE_TWITCH_CLIENT_ID — Twitch application Client ID
    VOXFORGE_TWITCH_TOKEN     — user access token, scope user:read:chat

Usage:
    python scripts/test_twitch_slice.py --channel <name> [--voice ID] [--max N]

Exit codes: 0 — success; 1 — credentials/channel error; 2 — no audio device.
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voxforge.core.runtime import DEFAULT_VOICE, SimpleModeController  # noqa: E402


def log(tag: str, text: str) -> None:
    print(f"[{tag}] {text}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Twitch -> audio slice driven by SimpleModeController"
    )
    parser.add_argument("--channel", required=True, help="Twitch channel name")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="Piper voice id")
    parser.add_argument("--max", type=int, default=0, help="stop after N messages")
    args = parser.parse_args()

    args.channel = args.channel.lstrip("#").strip()
    if not args.channel:
        log("error", "empty --channel")
        return 1

    # Fail fast on missing credentials (loads .env) before probing audio.
    from voxforge.chat.listeners import TwitchListener

    try:
        TwitchListener()._resolve_credentials()
    except RuntimeError as exc:
        log("fatal", str(exc))
        return 1

    # Audio check up front: exit 2 when no device, like the original slice.
    try:
        import sounddevice as sd

        devices = sd.query_devices()
    except Exception as exc:
        log("error", f"audio unavailable: {exc}")
        return 2
    if not devices:
        log("error", "no audio devices found")
        return 2

    t0 = time.perf_counter()
    controller = SimpleModeController(
        max_messages=args.max,
        on_status=lambda text, kind: log(kind, f"{text} (+{time.perf_counter() - t0:.1f}s)"),
    )
    try:
        controller.start(args.channel, args.voice)
    except (RuntimeError, ValueError) as exc:
        log("fatal", str(exc))
        return 1

    def _stop(*_args: object) -> None:
        controller.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _stop)
        except (OSError, ValueError):
            pass

    error = controller.wait()
    if error is not None:
        log("fatal", str(error))
        return 1 if isinstance(error, RuntimeError) else 2
    log("done", f"spoken messages: {controller.played}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
