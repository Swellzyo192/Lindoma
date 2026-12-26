"""Export shareable runtime diagnostics without chat text or local identifiers."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from lindoma.core.install_failure import CODES as INSTALL_ERROR_CODES
from lindoma.core.install_failure import HOSTS as INSTALL_HOSTS

_EVENTS = frozenset(
    {
        "session_started",
        "session_stopped",
        "chat_message_received",
        "chat_idle",
        "chat_capture_gap",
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
        "stream_timing",
        "stream_recovery",
        "silero_failure",
        "silero_repair",
        "silero_frontend_recovered",
        "silero_selfcheck",
        "system_health",
        "compute_backend",
        "startup_stage",
        "twitch_session_stage",
        "session_failure",
        "manual_tts_stage",
        "silero_prepare_stage",
        "twitch_account_action",
        "catalog_install_progress",
        "catalog_install_started",
        "catalog_install_stage",
        "catalog_install_finished",
    }
)
_NUMBERS = {
    "queue_wait_ms",
    "synthesis_ms",
    "rvc_ms",
    "audio_open_ms",
    "first_write_ms",
    "gap_ms",
    "latency_ms",
    "sequence",
    "ready_count",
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
    "engine": {"edge", "piper", "kokoro", "silero"},
    "fallback_to": {"edge", "piper", "kokoro", "silero"},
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
        "empty",
        "no_alphanumeric",
        "link",
        "blocked_word",
        "blocked_preset",
        "replacement_invalid",
        "synthesis_failed",
        "playback_failed",
        "processing_failed",
        "unsupported_text",
        "input_too_long",
        "stopped",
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
        "PortAudioError",
        "HTTPStatusError",
        "TwitchChannelError",
        "TwitchSessionError",
        "_TwitchConnectionConfigError",
        "SileroNotReadyError",
        "SileroWorkerError",
        "SileroTextError",
        "KokoroModelNotReady",
        "PiperModelNotReady",
        "PerformanceUnavailable",
    },
}
_MAX_LOG_LINE = 1024 * 1024


_INSTALL_ENUMS = {
    "error_code": INSTALL_ERROR_CODES,
    "host": INSTALL_HOSTS,
    "package": {
        "silero_v56",
        "silero_cis",
        "kokoro",
        "kokoro_ru_shared",
        "kokoro_ru_dima",
        "piper",
        "community",
    },
    "stage": {"verify", "model", "probe", "publish", "runtime", "unpack", "install", "wheel"},
    "outcome": {"ok", "error", "cancelled"},
}
_BUILTIN_PACKAGES = {"kokoro-v1.0.onnx": "kokoro", "ru_RU-irina-medium": "piper"}
_TAIL_BYTES = 512 * 1024
_MAX_RECORDS = 8192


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
    # Controller-local ordinal correlates capture, drop, synthesis and playback;
    # strip the random session prefix entirely. Never export Twitch/YouTube IDs.
    if kind in {
        "chat_message_received",
        "message_dropped",
        "synthesis_started",
        "synthesis_completed",
        "synthesis_failed",
        "playback_started",
        "playback_completed",
        "playback_failed",
        "stream_timing",
        "silero_failure",
        "silero_repair",
        "silero_frontend_recovered",
        "stream_recovery",
    }:
        mid = source.get("message_id")
        match = (
            re.fullmatch(r"[a-f0-9]{8}:([1-9][0-9]{0,11})", mid) if isinstance(mid, str) else None
        )
        if match:
            exported["sequence"] = int(match.group(1))
    if kind == "chat_capture_gap" and source.get("reason") in (
        "handshake_overflow",
        "handler_error",
    ):
        exported["reason"] = source["reason"]
        n = source.get("count")
        if type(n) is int and 0 < n <= 10**12:
            exported["count"] = n
    if kind == "system_health":
        counts = source.get("dropped_by_reason")
        if isinstance(counts, dict):
            exported["dropped_by_reason"] = {
                reason: n
                for reason, n in counts.items()
                if reason in _ENUMS["reason"] and type(n) is int and 0 <= n <= 10**12
            }
    if kind.startswith("catalog_install_"):
        for key, allowed in _INSTALL_ENUMS.items():
            value = source.get(key)
            if isinstance(value, str) and value in allowed:
                exported[key] = value
    if kind == "stream_recovery" and source.get("reason") in (
        "worker",
        "timeout",
        "text",
        "manual",
    ):
        exported["reason"] = source["reason"]
    if kind in {"silero_failure", "silero_repair", "silero_frontend_recovered", "silero_selfcheck"}:
        # Fixed stage codes only; never export exception strings, model paths,
        # request data, or model-specific error messages.
        allowed = {
            "stage": {
                "request",
                "normalization",
                "accent",
                "model_input",
                "model_system",
                "audio",
                "protocol",
                "cancel",
                "timeout",
                "not_ready",
            },
            "outcome": {"ok", "error", "cancelled"},
            "scope": {"stream", "test", "preview"},
        }
        for key, choices in allowed.items():
            value = source.get(key)
            if isinstance(value, str) and value in choices:
                exported[key] = value
    if kind == "silero_selfcheck":
        case = source.get("case")
        if type(case) is int and 1 <= case <= 4:
            exported["case"] = case
    if kind in ("stream_timing", "compute_backend"):
        device = source.get("compute_device")
        if isinstance(device, str) and device in {"cpu", "cuda", "directml"}:
            exported["compute_device"] = device
    if kind in {"manual_tts_stage", "silero_prepare_stage"}:
        stages = (
            {
                "engine_ready",
                "synthesis",
                "plugin",
                "playback_return",
                "prepare",
                "request_to_play",
                "first_write",
            }
            if kind == "manual_tts_stage"
            else {
                "hardware_plan",
                "model_load",
                "integrity",
                "worker_spawn",
                "gpu_probe",
                "warm_probe",
                "total",
            }
        )
        for key, allowed in {
            "stage": stages,
            "outcome": {"ok", "error", "cancelled", "busy"},
            "compute_device": {"cpu", "cuda", "directml"},
        }.items():
            value = source.get(key)
            if isinstance(value, str) and value in allowed:
                exported[key] = value
    if kind == "startup_stage":
        stage = source.get("stage")
        if isinstance(stage, str) and stage in {
            "profile_ready",
            "gui_import",
            "qt_application",
            "window_construct",
            "window_show",
            "event_loop",
        }:
            exported["stage"] = stage
    if kind == "catalog_install_progress":
        for key in ("percent", "downloaded_mb", "total_mb"):
            value = source.get(key)
            if (
                type(value) in (float, int)
                and 0 <= value <= (100 if key == "percent" else 65536)
                and math.isfinite(value)
            ):
                exported[key] = value
    if kind in {"twitch_session_stage", "session_failure"}:
        fields = (
            {
                "stage": {
                    "channel_input",
                    "credentials",
                    "client_login",
                    "token_validate",
                    "channel_lookup",
                    "eventsub_subscribe",
                },
                "outcome": {"ok", "error"},
                "error_code": {
                    "invalid_channel",
                    "not_configured",
                    "channel_not_found",
                    "auth",
                    "forbidden",
                    "conflict",
                    "api",
                    "network",
                    "unexpected",
                },
            }
            if kind == "twitch_session_stage"
            else {"stage": {"chat_connect", "voice_worker", "voice_prepare", "prefetch"}}
        )
        for key, allowed in fields.items():
            value = source.get(key)
            if isinstance(value, str) and value in allowed:
                exported[key] = value
    if kind == "twitch_account_action":
        for key, allowed in {
            "action": {"authorize", "verify", "logout"},
            "outcome": {"started", "ok", "error", "cancelled"},
            "error_code": {
                "offline",
                "client_missing",
                "client_invalid",
                "network",
                "denied",
                "expired",
                "validation",
                "vault",
                "save",
                "environment_override",
                "legacy_profile",
                "not_configured",
                "invalid_response",
                "cancelled",
                "unexpected",
                "callback_unavailable",
                "browser_unavailable",
            },
        }.items():
            value = source.get(key)
            if isinstance(value, str) and value in allowed:
                exported[key] = value
    if kind.startswith("voice_download_"):
        name = source.get("voice_id")
        if isinstance(name, str) and name in _BUILTIN_PACKAGES:
            exported["package"] = _BUILTIN_PACKAGES[name]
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
        # Create a new name atomically, without clobbering the original or an
        # unrelated existing file. Same directory keeps the link on one volume.
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return count


def _safe_tail(path):
    """Fixed-name ordinary files only, no pipes/reparse points, bounded live tail."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        return None
    fd = os.open(
        path,
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0),
    )
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
            return None
        offset = max(0, opened.st_size - _TAIL_BYTES)
        stream.seek(offset)
        chunk = stream.read(min(opened.st_size, _TAIL_BYTES))
        if offset:
            chunk = chunk.partition(b"\n")[2]
        return chunk, bool(offset)


def _event_time_ms(source):
    ts = source.get("ts")
    if not isinstance(ts, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z", ts
    ):
        return None
    try:
        # Never export absolute activity times, locale or the original string.
        return int(datetime.fromisoformat(ts[:-1] + "+00:00").timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def export_support_log(paths, destination):
    """Local-only bounded GUI report. CLI single-file contract remains unchanged."""
    from collections import deque

    from lindoma import __version__
    from lindoma.core.build_identity import portable_build_id
    from lindoma.core.logger import BACKUP_COUNT, LOG_FILENAME

    destination = Path(destination)
    if destination.suffix.lower() not in {".jsonl", ".txt"}:
        raise ValueError("unsupported report extension")
    identity = portable_build_id(paths)
    build = re.search(r" · ([0-9a-f]{12})$", identity or "")
    records = deque(maxlen=_MAX_RECORDS)
    files_read = 0
    truncated = False
    partial = False
    for number in range(min(BACKUP_COUNT, 5), -1, -1):
        try:
            tail = _safe_tail(paths.log_dir / (LOG_FILENAME + (f".{number}" if number else "")))
        except FileNotFoundError:
            continue  # Concurrent rotation.
        except OSError:
            partial = True
            continue
        if tail is None:
            continue
        files_read += 1
        tail, was_trimmed = tail
        truncated |= was_trimmed
        for line in tail.split(b"\n"):
            try:
                raw = json.loads(line)
                record = _safe_event(raw)
            except (ValueError, RecursionError):
                continue
            if record is not None:
                truncated |= len(records) == _MAX_RECORDS
                records.append((record, _event_time_ms(raw)))
    header = {
        "event": "diagnostic_report",
        "schema": 1,
        "app_version": __version__,
        "build_id": build.group(1) if build else "unknown",
        "platform": {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(
            sys.platform, "other"
        ),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "profile": "portable" if paths.portable else "standard",
        "log_status": "partial" if partial else "available" if files_read else "no_logs",
        "files_read": files_read,
        "records": len(records),
        "bounded_tail": True,
        "records_trimmed": bool(truncated),
    }
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=".lindoma-report-",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as out:
            temporary = Path(out.name)
            out.write(json.dumps(header) + "\n")
            origin = next((ms for _, ms in records if ms is not None), None)
            for r, ms in records:
                if ms is not None and 0 <= ms - origin <= 86400 * 1000 * 30:
                    r["elapsed_ms"] = ms - origin
                out.write(json.dumps(r, separators=(",", ":")) + "\n")
            out.flush()
            os.fsync(out.fileno())
        os.link(temporary, destination)  # Atomic no-overwrite publication.
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return header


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
