"""Export shareable runtime diagnostics without chat text or local identifiers."""

from __future__ import annotations

import argparse
import json
import math
import os
import stat
import tempfile
from collections import deque
from io import BytesIO
from pathlib import Path
from typing import cast

from lindoma.chat.twitch_session import SessionFailure
from lindoma.core.logger import BACKUP_COUNT, LOG_FILENAME, MAX_BYTES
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
    }
)
_NUMBERS = {
    "queue_size",
    "duration_ms",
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
    "stage": {"login", "validate", "channel", "subscribe"},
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
_MAX_RECORDS = 8191
_MAX_NUMBER = 1e15


def _safe_event(source: object) -> dict[str, object] | None:
    if not isinstance(source, dict):
        return None
    fields = cast("dict[str, object]", source)
    kind = fields.get("event")
    if not isinstance(kind, str) or kind not in _EVENTS:
        return None
    exported: dict[str, object] = {"event": kind}
    for key in _NUMBERS:
        value = fields.get(key)
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 <= value <= _MAX_NUMBER
            and math.isfinite(value)
        ):
            exported[key] = value
    for key, choices in _ENUMS.items():
        value = fields.get(key)
        if isinstance(value, str) and value in choices:
            exported[key] = value
    fallback = fields.get("fallback")
    if isinstance(fallback, bool):
        exported["fallback"] = fallback
    return exported


def _regular(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _read_tail(path: Path) -> tuple[bytes, tuple[int, int], bool]:
    info = path.lstat()
    if not _regular(info):
        message = "unsafe log file"
        raise OSError(message)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    try:
        with os.fdopen(fd, "rb", closefd=False) as stream:
            opened = os.fstat(fd)
            if not _regular(opened) or not os.path.samestat(info, opened):
                message = "log changed while opening"
                raise OSError(message)
            offset = max(0, opened.st_size - MAX_BYTES)
            starts_mid_line = False
            if offset:
                stream.seek(offset - 1)
                starts_mid_line = stream.read(1) != b"\n"
            expected = opened.st_size - offset
            data = stream.read(expected)
            clipped = bool(offset) or len(data) != expected
            if starts_mid_line:
                data = data.partition(b"\n")[2]
            return data, (opened.st_dev, opened.st_ino), clipped
    finally:
        os.close(fd)


def _events(data: bytes, limit: int) -> deque[dict[str, object]]:
    records: deque[dict[str, object]] = deque(maxlen=limit)
    for line in BytesIO(data):
        if len(line) > _MAX_LOG_LINE:
            continue
        try:
            record = _safe_event(json.loads(line))
        except (ValueError, RecursionError):
            continue
        if record is not None:
            records.append(record)
    return records


def _collect(source: Path) -> list[deque[dict[str, object]]]:
    batches: list[deque[dict[str, object]]] = []
    identities: set[tuple[int, int]] = set()
    remaining = _MAX_RECORDS
    backups = BACKUP_COUNT if source.name == LOG_FILENAME else 0
    for number in range(backups + 1):
        path = source.with_name(f"{source.name}.{number}") if number else source
        try:
            data, identity, clipped = _read_tail(path)
        except OSError as exc:
            if number:
                break
            if isinstance(exc, FileNotFoundError):
                continue
            raise
        if identity in identities:
            break
        identities.add(identity)
        records = _events(data, remaining)
        batches.append(records)
        remaining -= len(records)
        # Do not splice older history across a gap in the bounded tail.
        if clipped or remaining == 0:
            break
    if not batches:
        message = "no readable logs"
        raise FileNotFoundError(message)
    return batches


def export_diagnostics(source: Path, destination: Path) -> int:
    """Export recent events in chronological order without overwriting any file."""
    batches = _collect(source)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=".lindoma-diagnostics-",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            for records in reversed(batches):
                for record in records:
                    output.write(json.dumps(record, ensure_ascii=False) + "\n")
        # os.link creates the new name atomically and cannot clobber an existing file.
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return sum(map(len, batches))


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
