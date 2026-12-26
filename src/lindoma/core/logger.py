"""JSON-lines runtime logging for Lindoma.

One event per line, one line per event: that is the whole format. A line looks
like::

    {"ts":"2026-12-12T09:41:02.113Z","event":"synthesis_completed",
     "session_id":"3f9a1c07b2e4","duration_ms":812,"audio_bytes":24120,
     "engine":"piper","voice_id":"ru_RU-irina-medium"}

Why JSON lines: :mod:`scripts.analyze_logs` has to compute latency percentiles,
error rates and a memory trend, and a line-oriented format lets it stream the
file without loading it. A human reading the file is the secondary consumer.

Three invariants this module enforces:

* **Paths come from** :class:`lindoma.user_paths.UserDataPaths`. The log lives in
  ``<paths.log_dir>``, which is ``~/.config/lindoma/logs`` in profile mode and
  ``<root>/logs`` under ``--portable``. Nothing here knows about either layout -
  it asks the paths object.
* **Privacy by default.** Chat text is reduced to its length; channel, username
  and stable text fingerprints are omitted. Sensitive fields are masked. Full text is
  written only on DEBUG *and* when the user explicitly opts in via
  ``log_full_text`` in ``settings.json`` - both conditions, default off.
* **Logging never breaks the stream.** Every public helper swallows its own
  exceptions: a full disk or a locked file must not stop TTS.
"""

from __future__ import annotations

import hashlib
import json
import logging
import logging.handlers
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Sequence, Sized
from typing import NotRequired, TypedDict, cast

from lindoma.user_paths import UserDataPaths

__all__ = [
    "EventLogger",
    "get_logger",
    "get_event_logger",
    "monotonic_ms",
    "hash_text",
    "configure_logging",
    "reset_logging",
    "LOG_FILENAME",
]

LOG_FILENAME = "runtime.log"
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
HASH_PREFIX = 12

#: One process-wide session id - "session" here means "one process run", so the
#: controller's own start/stop pair is a separate, finer-grained event.
_SESSION_ID = uuid.uuid4().hex[:12]

#: level name -> logging level, for ``LINDOMA_LOG_LEVEL``.
_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
    "critical": logging.CRITICAL,
}

_lock = threading.Lock()
class _LoggingState(TypedDict):
    paths: UserDataPaths | None
    handler: logging.Handler | None
    path: Path | None
    handler_path: NotRequired[Path | None]


_state: _LoggingState = {"paths": None, "handler": None, "path": None}


# --------------------------------------------------------------------------
# formatter
# --------------------------------------------------------------------------


SECRET_KEY_HINTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "credential",
    "cookie",
    "authorization",
    "session_key",
)
REDACTED = "[REDACTED]"


def _redact_secrets(payload: dict[str, object]) -> dict[str, object]:
    """Redact secret fields recursively without mutating caller data."""
    def clean(value: object, *, depth: int) -> object:
        if depth > 12:
            return REDACTED
        if isinstance(value, dict):
            safe: dict[str, object] = {}
            for key, entry in cast(dict[object, object], value).items():
                if not isinstance(key, str):
                    continue
                hint = key.lower().replace("-", "_")
                sensitive = any(part in hint for part in SECRET_KEY_HINTS)
                # The root text field already went through the debug opt-in
                # policy. Do not retain nested text, raw error bodies or URLs.
                raw_nested = hint in {"text", "message", "body", "detail", "url"}
                safe[key] = (REDACTED if sensitive or (depth and raw_nested)
                             else clean(entry, depth=depth + 1))
            return safe
        if isinstance(value, (tuple, list)):
            return [clean(x, depth=depth + 1) for x in cast(Sequence[object], value)]
        if isinstance(value, BaseException):
            return type(value).__name__
        return value

    # The outer input is a dict and clean preserves that container kind.
    return cast(dict[str, object], clean(payload, depth=0))


class _JsonFormatter(logging.Formatter):
    """Render a records's pre-built ``event_payload`` dict as one JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload = getattr(record, "event_payload", None)
        if payload is None:  # a foreign record slipped in - keep it structured
            payload = {
                "ts": _now(),
                "event": "log",
                "session_id": _SESSION_ID,
                "level": record.levelname.lower(),
                "logger": record.name,
                "message": REDACTED,
            }
        # default=str keeps the line alive when a caller passes something odd
        # (a Path, an exception, a numpy scalar): stringifying one field is
        # always better than losing the whole event.
        return json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), default=str
        )


def _now() -> str:
    """UTC ISO-8601 with milliseconds and a ``Z`` suffix."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


# --------------------------------------------------------------------------
# secrets
# --------------------------------------------------------------------------


class TextHash(TypedDict):
    text_hash: str
    text_length: int


def hash_text(text: str) -> TextHash:
    """Reduce ``text`` to ``{"text_hash": <12 hex>, "text_length": <int>}``.

    This is what every text-bearing event stores. It is enough to correlate two
    log lines that refer to the same message and see how long it was.
    Do not share the hash as if it were anonymized data.
    """
    raw = (text or "").encode("utf-8", "replace")
    return {
        "text_hash": hashlib.sha256(raw).hexdigest()[:HASH_PREFIX],
        "text_length": len(text or ""),
    }


def _settings_allow_full_text(paths: UserDataPaths) -> bool:
    """Read the explicit ``log_full_text`` opt-in from ``settings.json``.

    Tolerant by design: a missing, unreadable or malformed settings file means
    "no", never an exception in a logging path.
    """
    try:
        path = paths.settings_file
        if not path.is_file():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        logging_section = data.get("logging")
        if isinstance(logging_section, dict):
            return logging_section.get("log_full_text") is True
        return data.get("log_full_text") is True
    except Exception:  # noqa: BLE001 - logging must never raise
        return False


# --------------------------------------------------------------------------
# handler plumbing
# --------------------------------------------------------------------------


def _resolve_level() -> int:
    """``LINDOMA_LOG_LEVEL`` (default INFO); unknown values fall back to INFO."""
    raw = (os.environ.get("LINDOMA_LOG_LEVEL") or "").strip().lower()
    return _LEVELS.get(raw, logging.INFO)


def _file_handler(log_path: Path) -> logging.Handler:
    """Rotating JSON-lines handler for ``log_path``.

    One handler per path per process: two loggers writing the same file through
    two handlers would rotate over each other's footing on Windows.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
        delay=True,
    )
    handler.setFormatter(_JsonFormatter())
    handler.setLevel(logging.NOTSET)
    return handler


def _console_handler() -> logging.Handler:
    """WARNING+ to stderr — the GUI/terminal is not a log tail."""
    handler = logging.StreamHandler()
    handler.setFormatter(_JsonFormatter())
    handler.setLevel(logging.WARNING)
    return handler


def _paths_for(paths: UserDataPaths | None) -> UserDataPaths:
    """Return ``paths`` or the process-wide one configured by ``apply_user_paths``."""
    if paths is not None:
        return paths
    configured = _state.get("paths")
    if configured is not None:
        return configured
    return UserDataPaths()


def configure_logging(paths: UserDataPaths | None = None) -> Path:
    """Bind the process-wide logging destination and return the log file path.

    Called from :func:`lindoma.user_paths.apply_user_paths` so a single
    ``--portable <root>`` flag moves the log inside the bundle root too.
    """
    target = _paths_for(paths)
    log_path = target.log_dir / LOG_FILENAME
    with _lock:
        old = _state.get("handler")
        _state["paths"] = target
        _state["path"] = log_path
        if _state.get("handler") is None or _state.get("handler_path") != log_path:
            if old is not None:
                try:
                    old.close()
                except Exception:  # noqa: BLE001
                    pass
            # A broken log destination (a file squatting on log_dir, a read-only
            # volume, a full disk) must degrade to console-only, never stop TTS:
            # apply_user_paths() calls this during startup.
            try:
                _state["handler"] = _file_handler(log_path)
                _state["handler_path"] = log_path
            except OSError:
                _state["handler"] = None
                _state["handler_path"] = None
    return log_path


def reset_logging() -> None:
    """Drop the cached handler and paths (tests, and mode switches)."""
    with _lock:
        handler = _state.get("handler")
        if handler is not None:
            try:
                handler.close()
            except Exception:  # noqa: BLE001
                pass
        _state.update({"paths": None, "handler": None, "path": None, "handler_path": None})
        # Detach the cached handler from every event logger we handed out.
        for name, logger in list(_LOGGERS.items()):
            for h in list(logger.handlers):
                if h is handler or isinstance(h, logging.handlers.RotatingFileHandler):
                    logger.removeHandler(h)
                    try:
                        h.close()
                    except Exception:  # noqa: BLE001
                        pass


_LOGGERS: dict[str, logging.Logger] = {}


def _build_logger(name: str) -> logging.Logger:
    """Create/refresh the underlying stdlib logger for ``name``."""
    py_name = f"lindoma.event.{name}"
    logger = logging.getLogger(py_name)
    logger.setLevel(_resolve_level())
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        file_handler = _state.get("handler")
        if file_handler is None:
            return logger
        logger.addHandler(file_handler)
        logger.addHandler(_console_handler())
        _LOGGERS[py_name] = logger
    return logger


# --------------------------------------------------------------------------
# the logger
# --------------------------------------------------------------------------


class EventLogger:
    """Emit structured events for one subsystem.

    ``log("event_name", **fields)`` is the whole API; the named helpers below
    exist so call sites cannot typo a field name. Level defaults to ``info``;
    pass ``level="warning"`` / ``"error"`` for the ones that should also reach
    the console.

    Every method is safe to call from any thread and never raises.
    """

    def __init__(self, name: str, paths: UserDataPaths | None = None) -> None:
        self.name = name
        self._paths = paths
        self._logger: logging.Logger | None = None
        self._resolved_paths: UserDataPaths | None = None

    # -- core --------------------------------------------------------------

    def _logger_for_call(self) -> tuple[logging.Logger | None, UserDataPaths]:
        """Resolve (and lazily build) the stdlib logger for this call.

        Logger construction is deferred to first use so importing a module that
        holds an ``EventLogger`` never creates the log file.
        """
        paths = _paths_for(self._paths)
        cached = self._logger
        # A handler-less state means reset_logging() ran (or the file handler
        # failed): drop the cached logger so we never write into a dead one.
        if _state.get("handler") is None:
            self._logger = None
            self._resolved_paths = None
            return None, paths
        if cached is None or self._resolved_paths is not paths:
            # No destination bound yet: stay silent instead of inventing one.
            # Production binds it from apply_user_paths(); tests bind it
            # explicitly when they want to assert on log content.
            self._logger = _build_logger(self.name)
            self._resolved_paths = paths
            cached = self._logger
        return cached, paths

    def _level_number(self, level: str) -> int:
        return _LEVELS.get(level.lower(), logging.INFO)

    def log(self, event: str, level: str = "info", **fields: object) -> None:
        """Write one event line. Never raises."""
        try:
            logger, paths = self._logger_for_call()
            if logger is None:
                return
            payload: dict[str, object] = {
                "ts": _now(),
                "event": event,
                "session_id": _SESSION_ID,
            }
            payload.update({k: v for k, v in fields.items() if v is not None})

            # SECRETS: a text field is never logged verbatim unless DEBUG *and*
            # the user opted in. Anything not JSON-serialisable is stringified.
            for identifier in ("channel", "user", "text_hash"):
                _ = payload.pop(identifier, None)
            if "text" in payload:
                text = payload.pop("text") or ""
                payload["text_length"] = len(cast(Sized, text))
                # DEBUG first: the settings read hits the disk, so skip it when
                # full-text could not be emitted anyway.
                if logger.isEnabledFor(logging.DEBUG) and _settings_allow_full_text(
                    paths
                ):
                    payload["text"] = text
                    payload["text_full"] = True

            payload["level"] = level.lower()
            payload = _redact_secrets(payload)
            logger.log(self._level_number(level), "", extra={"event_payload": payload})
        except Exception:  # noqa: BLE001 - logging must never break a stream
            pass

    # -- named events ------------------------------------------------------

    def chat_message_received(
        self, platform: str, channel: str, user: str, text: str, queue_size: int,
        message_id: str | None = None, *, text_length: int | None = None,
    ) -> None:
        # Metadata-only capture trace: even DEBUG cannot expose prefilter input.
        content = ({"text_length": text_length} if type(text_length) is int and text_length >= 0
                   else {"text": text})
        self.log(
            "chat_message_received",
            platform=platform,
            channel=channel,
            user=user,
            **content,
            queue_size=queue_size,
            **({"message_id": message_id} if message_id else {}),
        )

    def synthesis_started(
        self, engine: str, voice_id: str, message_id: str | None = None
    ) -> None:
        self.log(
            "synthesis_started", engine=engine, voice_id=voice_id,
            **({"message_id": message_id} if message_id else {}),
        )

    def synthesis_completed(
        self, engine: str, voice_id: str, duration_ms: float, audio_bytes: int,
        fallback: bool = False, message_id: str | None = None,
    ) -> None:
        self.log(
            "synthesis_completed",
            engine=engine,
            voice_id=voice_id,
            duration_ms=round(float(duration_ms), 2),
            audio_bytes=int(audio_bytes),
            **({"fallback": True} if fallback else {}),
            **({"message_id": message_id} if message_id else {}),
        )

    def synthesis_failed(
        self,
        error_type: str,
        fallback_to: str | None = None,
        engine: str | None = None,
        detail: str | None = None,
        message_id: str | None = None,
    ) -> None:
        self.log(
            "synthesis_failed",
            level="error",
            error_type=error_type,
            fallback_to=fallback_to,
            engine=engine,
            **({"message_id": message_id} if message_id else {}),
        )

    def playback_started(
        self, device: object, fallback: bool = False, message_id: str | None = None
    ) -> None:
        self.log(
            "playback_started",
            device=_device_label(device),
            **({"fallback": True} if fallback else {}),
            **({"message_id": message_id} if message_id else {}),
        )

    def playback_completed(
        self, duration_ms: float, device: object, fallback: bool = False,
        message_id: str | None = None,
    ) -> None:
        self.log(
            "playback_completed",
            duration_ms=round(float(duration_ms), 2),
            device=_device_label(device),
            **({"fallback": True} if fallback else {}),
            **({"message_id": message_id} if message_id else {}),
        )

    def playback_failed(
        self, error_type: str, device: object = None, detail: str | None = None,
        fallback: bool = False, message_id: str | None = None,
    ) -> None:
        self.log(
            "playback_failed",
            level="error",
            error_type=error_type,
            device=_device_label(device),
            **({"fallback": True} if fallback else {}),
            **({"message_id": message_id} if message_id else {}),
        )

    def message_dropped(
        self, reason: str, user: str, text: str, queue_size: int | None = None,
        message_id: str | None = None,
    ) -> None:
        """One line per dropped message: ``reason`` is queue_full|filter|stale."""
        self.log(
            "message_dropped",
            reason=reason,
            user=user,
            text=text,
            queue_size=queue_size,
            **({"message_id": message_id} if message_id else {}),
        )

    def chat_idle(self, channel: str, silent_s: float) -> None:
        """Explains a gap in ``chat_message_received``: no messages for N seconds."""
        self.log(
            "chat_idle",
            level="warning",
            channel=channel,
            silent_s=round(float(silent_s), 1),
        )

    def reconnect_attempt(
        self, platform: str, attempt: int, reason: str, backoff_s: float
    ) -> None:
        self.log(
            "reconnect_attempt",
            level="warning",
            platform=platform,
            attempt=int(attempt),
            reason=reason,
            backoff_s=round(float(backoff_s), 2),
        )

    def voice_download_started(self, voice_id: str) -> None:
        self.log("voice_download_started", voice_id=voice_id)

    def voice_download_completed(
        self, voice_id: str, bytes_written: int, duration_ms: float
    ) -> None:
        self.log(
            "voice_download_completed",
            voice_id=voice_id,
            bytes=int(bytes_written),
            duration_ms=round(float(duration_ms), 2),
        )

    def voice_download_failed(self, voice_id: str, error_type: str, bytes_written: int = 0) -> None:
        self.log(
            "voice_download_failed",
            level="error",
            voice_id=voice_id,
            error_type=error_type,
            bytes=int(bytes_written),
        )

    def system_health(
        self,
        memory_mb: float,
        cpu_percent: float,
        queue_size: int,
        messages_processed: int,
        uptime_s: float,
        dropped_by_reason: dict[str, int] | None = None,
    ) -> None:
        self.log(
            "system_health",
            memory_mb=round(float(memory_mb), 1),
            cpu_percent=round(float(cpu_percent), 1),
            queue_size=int(queue_size),
            messages_processed=int(messages_processed),
            uptime_s=round(float(uptime_s), 1),
            dropped_by_reason=dropped_by_reason or {},
        )

    def session_started(
        self, channel: str, voice: str, platform: str, reason: str = "start"
    ) -> None:
        self.log(
            "session_started",
            channel=channel,
            voice=voice,
            platform=platform,
            reason=reason,
        )

    def session_stopped(
        self,
        channel: str,
        voice: str,
        platform: str,
        reason: str = "stop",
        played: int | None = None,
    ) -> None:
        self.log(
            "session_stopped",
            channel=channel,
            voice=voice,
            platform=platform,
            reason=reason,
            messages_processed=played,
        )


def _device_label(device: object) -> str:
    """Render a device selector as a short string (``None`` = system default)."""
    if device is None:
        return "default"
    return str(device)


def get_logger(name: str, paths: UserDataPaths | None = None) -> EventLogger:
    """Return an :class:`EventLogger` for subsystem ``name``."""
    return EventLogger(name, paths=paths)


def get_event_logger(name: str, paths: UserDataPaths | None = None) -> EventLogger:
    """Alias kept for symmetry with the spec's naming."""
    return EventLogger(name, paths=paths)


def monotonic_ms(start: float) -> float:
    """Milliseconds elapsed since ``start`` (a ``time.perf_counter()`` value)."""
    return (time.perf_counter() - start) * 1000.0
