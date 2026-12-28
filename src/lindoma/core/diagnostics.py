"""Export shareable runtime diagnostics without chat text or local identifiers."""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from pathlib import Path

from lindoma.chat.twitch_session import SessionFailure
from lindoma.core.voice_effect import EFFECT_FAILURES
from lindoma.tts.silero_errors import FAILURES

_EVENTS = frozenset(
    {
        "session_started",
        "session_stopped",
        "chat_message_received",
        "chat_idle",
        "connect_failed",
        "chat_handler_failed",
        "message_dropped",
        "synthesis_started",
        "synthesis_completed",
        "synthesis_failed",
        "playback_started",
        "playback_completed",
        "playback_failed",
        "reconnect_attempt",
        "voice_download_started",
        "voice_download_completed",
        "voice_download_failed",
        "system_health",
        "voice_effect_completed",
        "voice_effect_failed",
        "internal_error",
        "stream_latency_summary",
        "stream_turn_summary",
    }
)
_NUMBERS = {
    "queue_size",
    "duration_ms",
    "samples",
    "p50_ms",
    "p95_ms",
    "cancelled_turns",
    "removed_waiting",
    "audio_bytes",
    "silent_s",
    "attempt",
    "backoff_s",
    "bytes",
    "memory_mb",
    "cpu_percent",
    "messages_processed",
    "uptime_s",
    "text_length",
}
_ENUMS = {
    "level": {"debug", "info", "warning", "error", "critical"},
    "engine": {"edge", "piper", "kokoro", "kokoro_ru", "silero", "silero_cis"},
    "fallback_to": {"edge", "piper", "kokoro", "kokoro_ru", "silero", "silero_cis"},
    "platform": {"twitch", "youtube", "kick"},
    "reason": {
        "start",
        "stop",
        "user",
        "completed",
        "error",
        "filter",
        "cooldown",
        "queue_full",
        "focus_filtered",
        "duplicate_grouped",
        "stale",
        "disconnected",
        "cleared",
        "skipped",
        "no_alphanumeric",
        "link",
        "blocked_word",
        "blocked_preset",
        "replacement_invalid",
        "no_speech",
        "unreadable",
        "input_length",
        "expanded_length",
    },
    "stage": {
        "login",
        "validate",
        "channel",
        "subscribe",
        "intake",
        "turn_wait",
        "voice_load",
        "synthesis",
        "first_write",
        "intake_to_write",
        "playback",
    },
    "error_type": {
        "Timeout",
        "TimeoutError",
        "OSError",
        "ConnectionError",
        "RuntimeError",
        "ModuleNotFoundError",
        "FileNotFoundError",
        "ValueError",
        "TypeError",
        "AttributeError",
        "KeyError",
        "IndexError",
        "PortAudioError",
        "HTTPStatusError",
        "network",
        *SessionFailure,
        *FAILURES,
        *EFFECT_FAILURES,
    },
}
_MAX_LOG_LINE = 1024 * 1024


def _safe_event(source: object) -> dict | None:
    if not isinstance(source, dict):
        return None
    kind = source.get("event")
    if not isinstance(kind, str) or kind not in _EVENTS:
        return None
    exported: dict = {"event": kind}
    for key in _NUMBERS:
        value = source.get(key)
        if type(value) in (int, float) and 0 <= value <= 1e15 and math.isfinite(value):
            exported[key] = value
    for key, choices in _ENUMS.items():
        value = source.get(key)
        if isinstance(value, str) and value in choices:
            exported[key] = value
    if type(source.get("fallback")) is bool:
        exported["fallback"] = source["fallback"]
    return exported


def export_diagnostics(source: Path, destination: Path) -> int:
    """Create a new export; never overwrite the source or any other file."""
    temporary: Path | None = None
    count = 0
    try:
        with (
            source.open("rb") as incoming,
            tempfile.NamedTemporaryFile(
                dir=destination.parent,
                prefix=".lindoma-diagnostics-",
                mode="w",
                encoding="utf-8",
                delete=False,
            ) as output,
        ):
            temporary = Path(output.name)
            while line := incoming.readline(_MAX_LOG_LINE + 1):
                if len(line) > _MAX_LOG_LINE:
                    while line and not line.endswith(b"\n"):
                        line = incoming.readline(_MAX_LOG_LINE + 1)
                    continue
                try:
                    record = _safe_event(json.loads(line))
                except (ValueError, RecursionError):
                    continue
                if record is not None:
                    output.write(json.dumps(record, ensure_ascii=False) + "\n")
                    count += 1
        # os.link creates the new name atomically and cannot clobber an existing file.
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        count = export_diagnostics(args.log, args.output)
    except OSError as exc:
        parser.exit(1, f"Diagnostics export failed: {type(exc).__name__}\n")
    print(f"Exported {count} events without raw messages or local identifiers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
