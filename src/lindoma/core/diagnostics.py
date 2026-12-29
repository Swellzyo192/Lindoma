"""Export shareable runtime diagnostics without chat text or local identifiers."""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict, TypeGuard, cast

from lindoma import __version__, build_info
from lindoma.chat.twitch_session import SessionFailure
from lindoma.core.diagnostic_reader import RECORD_BYTES, LogTail, read_tail
from lindoma.core.logger import BACKUP_COUNT, LOG_FILENAME, MAX_BYTES
from lindoma.core.voice_effect import EFFECT_FAILURES
from lindoma.tts.silero_errors import FAILURES

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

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
_MAX_RECORDS = 8191  # The profile reader accepts 8192 rows including the header.
_MAX_BACKUPS = 5
_MAX_ELAPSED_MS = 30 * 86_400_000
_HEX = frozenset("0123456789abcdef")
_MESSAGE_EVENTS = frozenset(
    {
        "chat_message_received",
        "message_dropped",
        "synthesis_started",
        "synthesis_completed",
        "synthesis_failed",
        "playback_started",
        "playback_completed",
        "playback_failed",
    }
)
_MAX_NUMBER = 1e15
_MAX_ORDINAL_DIGITS = 12
_TIMESTAMP_LENGTH = 24
_MAX_MANIFEST_BYTES = 4096


def _exact_number(value: object) -> TypeGuard[int | float]:
    return type(value) in (int, float)


def _safe_event(source: object) -> dict[str, object] | None:
    if not isinstance(source, dict):
        return None
    data = cast("Mapping[str, object]", source)
    kind = data.get("event")
    if not isinstance(kind, str) or kind not in _EVENTS:
        return None
    exported: dict[str, object] = {"event": kind}
    for key in _NUMBERS:
        value = data.get(key)
        if _exact_number(value) and 0 <= value <= _MAX_NUMBER and math.isfinite(value):
            exported[key] = value
    for key, choices in _ENUMS.items():
        value = data.get(key)
        if isinstance(value, str) and value in choices:
            exported[key] = value
    if type(data.get("fallback")) is bool:
        exported["fallback"] = data["fallback"]
    return exported


def _hex_id(value: object, length: int) -> str | None:
    if isinstance(value, str) and len(value) == length and all(c in _HEX for c in value):
        return value
    return None


def _message_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    prefix, separator, number = value.partition(":")
    if not separator or _hex_id(prefix, 8) is None:
        return None
    if (
        0 < len(number) <= _MAX_ORDINAL_DIGITS
        and number.isascii()
        and number.isdecimal()
        and not number.startswith("0")
    ):
        return value
    return None


def _time_ms(value: object) -> int | None:
    if not isinstance(value, str) or len(value) != _TIMESTAMP_LENGTH or not value.endswith("Z"):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    if stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z") != value:
        return None
    delta = stamp - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


@dataclass(frozen=True)
class _Event:
    fields: dict[str, object]
    session: str | None
    message: str | None
    time_ms: int | None


def _decode(line: bytes) -> tuple[_Event | None, bool]:
    oversized = len(line) > RECORD_BYTES
    if oversized or not line.strip():
        return None, oversized
    try:
        raw: object = json.loads(line)
    except (ValueError, RecursionError):
        return None, True
    if not isinstance(raw, dict):
        return None, True
    data = cast("Mapping[str, object]", raw)
    fields = _safe_event(data)
    if fields is None:
        return None, not isinstance(data.get("event"), str)
    kind = data.get("event")
    message = _message_id(data.get("message_id")) if kind in _MESSAGE_EVENTS else None
    return _Event(
        fields, _hex_id(data.get("session_id"), 12), message, _time_ms(data.get("ts"))
    ), False


class _ReportSequence:
    """Keep report-only ordinals; no relationship with original message numbers."""

    def __init__(self) -> None:
        self._session: str | None = None
        self._numbers: dict[str, int] = {}
        self._next = 1
        self._origin: int | None = None
        self._last_time: int | None = None

    def _reset(self, session: str | None) -> None:
        self._session = session
        self._numbers.clear()
        self._origin = self._last_time = None

    def _elapsed(self, stamp: int | None) -> int | None:
        if stamp is None:
            return None
        if self._origin is None:
            self._origin = stamp
        elapsed = stamp - self._origin
        if self._last_time is not None and stamp < self._last_time:
            return None
        if not 0 <= elapsed <= _MAX_ELAPSED_MS:
            return None
        self._last_time = stamp
        return elapsed

    def _number(self, message: str) -> int:
        if message not in self._numbers:
            self._numbers[message] = self._next
            self._next += 1
        return self._numbers[message]

    def enrich(self, event: _Event) -> dict[str, object]:
        row = dict(event.fields)
        kind = row["event"]
        if event.session != self._session or kind == "session_started":
            self._reset(event.session)
        if event.session is not None:
            if event.message is not None:
                row["sequence"] = self._number(event.message)
            if (elapsed := self._elapsed(event.time_ms)) is not None:
                row["elapsed_ms"] = elapsed
        if kind == "session_stopped":
            self._reset(None)
        return row


@dataclass
class _Collection:
    records: deque[_Event] = field(default_factory=lambda: deque(maxlen=_MAX_RECORDS))
    identities: set[tuple[int, int]] = field(default_factory=set)
    files_read: int = 0
    partial: bool = False
    trimmed: bool = False

    def add(self, tail: LogTail) -> None:
        if tail.identity[1]:
            if tail.identity in self.identities:
                self.partial = True
                return
            self.identities.add(tail.identity)
        self.files_read += 1
        self.partial |= tail.partial
        if tail.trimmed:
            # A byte-clipped file breaks continuity with previous rotations.
            self.records.clear()
            self.trimmed = True
        for line in tail.lines:
            event, invalid = _decode(line)
            self.partial |= invalid
            if event is not None:
                self.trimmed |= len(self.records) == _MAX_RECORDS
                self.records.append(event)


class DiagnosticReport(TypedDict):
    event: Literal["diagnostic_report"]
    schema: Literal[1]
    app_version: str
    build_id: str
    platform: str
    python: str
    log_status: Literal["available", "partial"]
    files_read: int
    records: int
    bounded_tail: Literal[True]
    records_trimmed: bool


def _build_id() -> str:
    try:
        manifest = build_info.BUILD_INFO
        if manifest.lstat().st_size > _MAX_MANIFEST_BYTES:
            return "unknown"
        tail = read_tail(manifest, complete_lines=False)
        content = b"\n".join(tail.lines)
        if tail.partial or tail.trimmed or len(content) > _MAX_MANIFEST_BYTES:
            return "unknown"
        raw: object = json.loads(content)
    except (OSError, ValueError, RecursionError):
        return "unknown"
    if isinstance(raw, dict):
        commit = cast("Mapping[str, object]", raw).get("commit")
        if (
            isinstance(commit, str)
            and len(commit) in (12, 40, 64)
            and all(c in _HEX for c in commit)
        ):
            return commit[:12]
    return "unknown"


def _header(log: _Collection) -> DiagnosticReport:
    import sys

    return {
        "event": "diagnostic_report",
        "schema": 1,
        "app_version": __version__,
        "build_id": _build_id(),
        "platform": {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(
            sys.platform, "other"
        ),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "log_status": "partial" if log.partial else "available",
        "files_read": log.files_read,
        "records": len(log.records),
        "bounded_tail": True,
        "records_trimmed": log.trimmed,
    }


def _collect_rotations(source: Path) -> _Collection:
    result = _Collection()
    for number in range(min(BACKUP_COUNT, _MAX_BACKUPS), -1, -1):
        path = source.with_name(f"{source.name}.{number}") if number else source
        try:
            result.add(read_tail(path, complete_lines=True, byte_limit=MAX_BYTES, line_limit=None))
        except FileNotFoundError:
            if result.files_read:
                result.partial = True
        except OSError:
            result.partial = True
    if not result.files_read:
        message = "no readable logs"
        if result.partial:
            raise OSError(message)
        raise FileNotFoundError(message)
    return result


def _publish(destination: Path, rows: Iterable[Mapping[str, object]]) -> None:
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
            for record in rows:
                output.write(json.dumps(dict(record), ensure_ascii=False) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def export_diagnostics(source: Path, destination: Path) -> int:
    """Legacy single-file export; bounded, without a header or source identifiers."""
    logs = _Collection()
    logs.add(read_tail(source, complete_lines=False))
    _publish(destination, (event.fields for event in logs.records))
    return len(logs.records)


def _report_rows(header: DiagnosticReport, logs: _Collection) -> Iterator[Mapping[str, object]]:
    yield header
    sequence = _ReportSequence()
    for event in logs.records:
        yield sequence.enrich(event)


def export_support_log(source: Path, destination: Path) -> DiagnosticReport:
    """Export the newest eligible events across rotations, in chronological order."""
    if source.name != LOG_FILENAME:
        message = "report source must be runtime.log"
        raise ValueError(message)
    names = {LOG_FILENAME, *(f"{LOG_FILENAME}.{n}" for n in range(1, _MAX_BACKUPS + 1))}
    if destination.name in names and source.parent.resolve() == destination.parent.resolve():
        message = "destination is a reserved runtime log"
        raise FileExistsError(message)
    logs = _collect_rotations(source)
    header = _header(logs)
    _publish(destination, _report_rows(header, logs))
    return header


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--report",
        action="store_true",
        help="include bounded rotated runtime logs and a report header",
    )
    args = parser.parse_args()
    try:
        count = (
            export_support_log(args.log, args.output)["records"]
            if args.report
            else export_diagnostics(args.log, args.output)
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Diagnostics export failed: {type(exc).__name__}\n")
    print(f"Exported {count} events without raw messages or local identifiers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
