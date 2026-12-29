"""Tests for the runtime event logger.

Covers: rotation, event schema, privacy of
chat text, and portable-mode placement. Everything runs against a temporary
``UserDataPaths`` root so the real profile log is never touched.
"""

from __future__ import annotations

import json
import logging
from operator import methodcaller
from pathlib import Path
from typing import Any, cast

import pytest
from stream_session import Session, wait_for

from lindoma.core import logger as evt
from lindoma.core.diagnostics import export_diagnostics
from lindoma.core.message_filters import FilterSettings
from lindoma.user_paths import UserDataPaths


@pytest.fixture
def paths(tmp_path: Path) -> UserDataPaths:
    """A throwaway user-data root with its own logs dir.

    ``portable=True`` is essential: without it ``UserDataPaths`` ignores ``root``
    and points at the real ``~/.config/lindoma`` - which would pollute the
    developer's own log and let one test's lines leak into another's.
    """
    p = UserDataPaths(root=tmp_path, portable=True)
    evt.reset_logging()
    evt.configure_logging(p)
    yield p
    evt.reset_logging()


def read_lines(paths: UserDataPaths) -> list[dict[str, Any]]:
    log_path = paths.log_dir / evt.LOG_FILENAME
    if not log_path.is_file():
        return []
    out = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def test_one_event_per_line_with_common_fields(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    log.session_started(voice="ru_RU-irina-medium", platform="twitch")

    lines = read_lines(paths)
    assert len(lines) == 1
    event = lines[0]
    assert event["event"] == "session_started"
    assert event["ts"].endswith("Z") and "T" in event["ts"]
    assert isinstance(event["session_id"], str) and len(event["session_id"]) == 12
    assert event["voice"] == "ru_RU-irina-medium"
    assert event["platform"] == "twitch"


@pytest.mark.parametrize(
    "emit,event,required",
    [
        (
            methodcaller("chat_message_received", platform="twitch", text="hi", queue_size=3),
            "chat_message_received",
            {"platform", "text_length", "queue_size"},
        ),
        (
            lambda log: log.synthesis_started(engine="piper", voice_id="v"),
            "synthesis_started",
            {"engine", "voice_id"},
        ),
        (
            lambda log: log.synthesis_completed(
                engine="piper", voice_id="v", duration_ms=12.5, audio_bytes=1000
            ),
            "synthesis_completed",
            {"duration_ms", "audio_bytes", "engine", "voice_id"},
        ),
        (
            lambda log: log.synthesis_failed(error_type="ValueError", fallback_to="piper"),
            "synthesis_failed",
            {"error_type", "fallback_to"},
        ),
        (
            lambda log: log.playback_started(device=None),
            "playback_started",
            {"device"},
        ),
        (
            lambda log: log.playback_completed(duration_ms=300.0, device="default"),
            "playback_completed",
            {"duration_ms", "device"},
        ),
        (
            lambda log: log.playback_failed(error_type="OSError"),
            "playback_failed",
            {"error_type"},
        ),
        (
            lambda log: log.reconnect_attempt(
                platform="twitch", attempt=2, reason="TimeoutError", backoff_s=4.0
            ),
            "reconnect_attempt",
            {"platform", "attempt", "reason", "backoff_s"},
        ),
        (
            lambda log: log.voice_download_started(voice_id="v"),
            "voice_download_started",
            {"voice_id"},
        ),
        (
            lambda log: log.voice_download_completed(
                voice_id="v", bytes_written=10, duration_ms=5.0
            ),
            "voice_download_completed",
            {"voice_id", "bytes", "duration_ms"},
        ),
        (
            lambda log: log.voice_download_failed(voice_id="v", error_type="HTTPError"),
            "voice_download_failed",
            {"voice_id", "error_type"},
        ),
        (
            lambda log: log.system_health(
                memory_mb=100.0,
                cpu_percent=3.0,
                queue_size=0,
                messages_processed=4,
                uptime_s=60.0,
            ),
            "system_health",
            {"memory_mb", "cpu_percent", "queue_size", "messages_processed", "uptime_s"},
        ),
        (
            methodcaller("session_started", voice="v", platform="twitch"),
            "session_started",
            {"voice", "platform", "reason"},
        ),
        (
            methodcaller("session_stopped", voice="v", platform="twitch"),
            "session_stopped",
            {"voice", "platform", "reason"},
        ),
    ],
)
def test_event_schema(paths: UserDataPaths, emit, event, required):
    log = evt.get_logger("test", paths=paths)
    emit(log)
    lines = read_lines(paths)
    assert len(lines) == 1
    record = lines[0]
    assert record["event"] == event
    missing = required - record.keys()
    assert not missing, f"{event} missing {missing}"
    for key in ("ts", "event", "session_id"):
        assert key in record


def test_chat_text_never_appears_verbatim(paths: UserDataPaths):
    marker = "SECRET-MARKER-9f3a2b"
    log = evt.get_logger("test", paths=paths)
    log.chat_message_received(platform="twitch", text=f"привет {marker}", queue_size=1)

    raw = (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")
    assert marker not in raw
    event = read_lines(paths)[0]
    assert event["text_length"] == len(f"привет {marker}")
    assert "text" not in event


def test_log_of_a_chat_has_no_names_channel_or_text(
    paths: UserDataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = FilterSettings(cooldown_seconds=0, swear_words=["blocked"])
    spoken, rejected = "private phrase", "blocked fixture"
    with Session(monkeypatch, settings=settings) as session:
        session.push(rejected, spoken)
        assert wait_for(lambda: session.controller.played == 1)

    raw = (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")
    for private in (spoken, rejected, "viewer", "channel_one"):
        assert private not in raw
    events = {event["event"]: event for event in read_lines(paths)}
    received = events["chat_message_received"]
    assert received["text_length"] == len(spoken)
    assert events["message_dropped"]["text_length"] == len(rejected)
    assert events["playback_completed"]["message_id"] == received["message_id"]


def test_full_text_only_with_optin_and_debug(paths: UserDataPaths, monkeypatch):
    marker = "FULL-TEXT-MARKER"
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file.write_text(
        json.dumps({"logging": {"log_full_text": True}}), encoding="utf-8"
    )
    log = evt.get_logger("test", paths=paths)

    log.chat_message_received(platform="twitch", text=marker, queue_size=1)
    assert marker not in (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")

    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "debug")
    evt.reset_logging()
    evt.configure_logging(paths)
    debug_log = evt.get_logger("test", paths=paths)
    debug_log.chat_message_received(platform="twitch", text=marker, queue_size=1)
    raw = (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")
    assert marker in raw


@pytest.mark.parametrize("nested", [False, True], ids=["legacy", "logging-section"])
@pytest.mark.parametrize(
    "value", [False, None, "false", "true", 1, [True], {"enabled": True}, True]
)
def test_debug_logging_requires_literal_json_true(paths, monkeypatch, nested, value):
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "debug")
    evt.reset_logging()
    evt.configure_logging(paths)
    settings = {"log_full_text": value}
    if nested:
        settings = {"logging": settings, "log_full_text": True}
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file.write_text(json.dumps(settings), encoding="utf-8")

    marker = "private chat text"
    evt.get_logger("test", paths=paths).chat_message_received(
        platform="twitch", text=marker, queue_size=1
    )
    (event,) = read_lines(paths)
    assert event["text_length"] == len(marker)
    if value is True:
        assert event["text"] == marker and event["text_full"] is True
    else:
        assert "text" not in event and "text_full" not in event
        assert marker not in (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")


def test_rotation_splits_and_caps_backups(paths: UserDataPaths):
    log_path = paths.log_dir / evt.LOG_FILENAME
    handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=200 * 1024, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(evt._JsonFormatter())
    payload = "x" * 1000
    for _ in range(600):
        record = logging.LogRecord(
            name="t", level=logging.INFO, pathname="", lineno=0, msg="", args=(), exc_info=None
        )
        record.event_payload = {
            "ts": evt._now(),
            "event": "synthetic",
            "session_id": "x" * 12,
            "blob": payload,
        }
        handler.emit(record)
    handler.close()

    backups = sorted(log_path.parent.glob("runtime.log.*"))
    assert len(backups) <= 2
    assert all(b.stat().st_size <= 200 * 1024 for b in backups)


def test_level_from_environment(paths: UserDataPaths, monkeypatch):
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "WARNING")
    evt.reset_logging()
    evt.configure_logging(paths)
    log = evt.get_logger("test", paths=paths)
    log.session_started(voice="v", platform="twitch")
    log.playback_failed(error_type="OSError")
    events = [e["event"] for e in read_lines(paths)]
    assert events == ["playback_failed"]


def test_console_handler_is_warning_only(paths: UserDataPaths):
    console = evt._console_handler()
    assert console.level == logging.WARNING


def test_portable_log_lives_inside_root(tmp_path: Path, monkeypatch):
    root = tmp_path / "portable-root"
    root.mkdir()
    profile = tmp_path / "profile"

    monkeypatch.setattr(UserDataPaths, "_default_root", lambda self: profile, raising=False)
    evt.reset_logging()

    from lindoma.user_paths import apply_user_paths

    portable = UserDataPaths(root=root, portable=True)
    apply_user_paths(portable)

    log = evt.get_logger("test")
    log.session_started(voice="v", platform="twitch")

    inside = list(root.rglob(evt.LOG_FILENAME))
    assert inside, "log not created inside the portable root"
    assert not list(profile.rglob(evt.LOG_FILENAME))
    evt.reset_logging()


def test_no_logger_is_silent_before_configuration(tmp_path: Path):
    """A get_logger() call with nothing configured must not create a file."""
    evt.reset_logging()
    log = evt.get_logger("test", paths=UserDataPaths(root=tmp_path))
    log.session_started(voice="v", platform="twitch")
    assert not list(tmp_path.rglob(evt.LOG_FILENAME))


def test_non_serialisable_field_keeps_the_line(paths: UserDataPaths):
    """A Path/object field must be stringified, not swallow the whole event."""
    log = evt.get_logger("test", paths=paths)
    log.log("weird_event", level="info", path=Path("/tmp/x"), obj=object())
    lines = read_lines(paths)
    assert len(lines) == 1
    assert lines[0]["event"] == "weird_event"
    assert isinstance(lines[0]["path"], str)


def test_broken_log_dir_degrades_to_console_only(tmp_path: Path):
    """A file squatting on log_dir must not raise out of configure_logging."""
    root = tmp_path / "root"
    root.mkdir()
    (root / "logs").write_text("I am not a directory", encoding="utf-8")

    evt.reset_logging()
    broken = UserDataPaths(root=root, portable=True)
    path = evt.configure_logging(broken)
    assert path.name == evt.LOG_FILENAME

    log = evt.get_logger("test", paths=broken)
    log.playback_failed(error_type="OSError")
    evt.reset_logging()


def test_secret_looking_fields_are_redacted(paths: UserDataPaths) -> None:
    """A synthetic credential handed to a log call must never reach disk verbatim."""
    log = evt.get_logger("test", paths=paths)
    fields = ("oauth_token", "client_secret", "api_key", "cookie")
    marker = "synthetic fixture credential value"
    log.log("connect", level="info", channel="twitch", **dict.fromkeys(fields, marker))
    raw = (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")
    (line,) = _decoded_events(raw)
    for field in fields:
        assert line[field] == evt.REDACTED, field
    assert marker not in raw
    assert "channel" not in line


def test_public_helpers_are_exported():
    for name in ("get_logger", "get_event_logger", "monotonic_ms"):
        assert name in evt.__all__


def test_reset_logging_drops_the_cached_logger(paths: UserDataPaths):
    """After reset_logging(), a cached EventLogger must go silent, not write."""
    log = evt.get_logger("test", paths=paths)
    log.session_started(voice="v", platform="twitch")
    assert len(read_lines(paths)) == 1

    evt.reset_logging()
    log.session_started(voice="v", platform="twitch")
    assert len(read_lines(paths)) == 1  # nothing appended

    evt.configure_logging(paths)
    log.session_started(voice="v", platform="twitch")
    assert len(read_lines(paths)) == 2


def test_synthesis_failed_logs_type_not_raw_detail(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    log.synthesis_failed(
        error_type="ModuleNotFoundError",
        engine="edge",
        detail="ModuleNotFoundError: No module named 'x'",
    )
    line = read_lines(paths)[0]
    assert "detail" not in line
    assert line["error_type"] == "ModuleNotFoundError"


def test_playback_failed_logs_type_not_raw_detail(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    log.playback_failed(error_type="OSError", detail="OSError: device busy")
    assert "detail" not in read_lines(paths)[0]
    assert read_lines(paths)[0]["error_type"] == "OSError"


def test_message_dropped_keeps_only_the_length(paths: UserDataPaths) -> None:
    log = evt.get_logger("test", paths=paths)
    log.message_dropped(reason="queue_full", text="привет мир", queue_size=100)
    line = read_lines(paths)[0]
    assert line["event"] == "message_dropped"
    assert line["reason"] == "queue_full"
    assert line["text_length"] == len("привет мир")
    assert "text" not in line


def test_system_health_reports_dropped_by_reason(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    log.system_health(
        memory_mb=1.0,
        cpu_percent=2.0,
        queue_size=3,
        messages_processed=4,
        uptime_s=5.0,
        dropped_by_reason={"queue_full": 2, "filter": 1},
    )
    assert read_lines(paths)[0]["dropped_by_reason"] == {"queue_full": 2, "filter": 1}


def test_chat_idle_event(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    log.chat_idle(137.44)
    line = read_lines(paths)[0]
    assert line["event"] == "chat_idle"
    assert line["silent_s"] == 137.4
    assert line["level"] == "warning"


def test_nested_metadata_keeps_only_safe_content(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    extra = {
        "items": [
            {
                "authorization": "fake-secret",
                "url": "private-url",
                "message": "chat message",
                "channel": "synthetic_channel",
                "user": "synthetic_viewer",
                "text_hash": "synthetic_fingerprint",
                "count": 2,
            }
        ]
    }
    log.log("test_event", extra=extra)
    entry = read_lines(paths)[0]["extra"]["items"][0]
    assert entry == {
        "authorization": evt.REDACTED,
        "url": evt.REDACTED,
        "message": evt.REDACTED,
        "count": 2,
    }
    assert extra["items"][0]["authorization"] == "fake-secret"
    assert extra["items"][0]["user"] == "synthetic_viewer"


def _decoded_events(raw: str) -> list[dict[str, object]]:
    return [cast("dict[str, object]", json.loads(line)) for line in raw.splitlines()]


def test_regular_chat_log_and_warning_console_omit_identifiers(
    paths: UserDataPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    channel = "synthetic_private_channel"
    user = "synthetic_private_viewer"
    text = "synthetic private message"
    local_id = "local:1"
    digest = "synthetic_stable_fingerprint"
    log = evt.get_logger("privacy", paths=paths)
    log.session_started(voice="fixture-voice", platform="twitch")
    log.chat_message_received("twitch", text, 1, local_id)
    log.message_dropped("stale", text, 0, local_id)
    log.chat_idle(120.0)
    log.session_stopped("fixture-voice", "twitch", played=0)
    log.log("fixture", channel=channel, user=user, text_hash=digest, text=text, text_full=True)
    raw = (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")
    warning = capsys.readouterr().err
    assert "chat_idle" in warning
    for marker in (channel, user, text, digest, "text_hash", "text_full"):
        assert marker not in raw
        assert marker not in warning
    records = _decoded_events(raw)
    assert records[1]["message_id"] == local_id
    assert records[1]["text_length"] == len(text)
    assert records[1]["queue_size"] == 1
    assert records[2]["message_id"] == local_id
    assert records[2]["reason"] == "stale"
    assert records[3]["silent_s"] == 120.0
    assert records[4]["messages_processed"] == 0


def test_running_mocked_chat_keeps_technical_correlation(
    paths: UserDataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = FilterSettings(cooldown_seconds=0, swear_words=["blocked"])
    canary = "private_fixture_phrase"
    rejected = "blocked fixture"
    with Session(monkeypatch, settings=settings) as session:
        session.push(rejected, canary)
        assert wait_for(lambda: session.controller.played == 1)
    raw = (paths.log_dir / evt.LOG_FILENAME).read_text(encoding="utf-8")
    for marker in (canary, rejected, "viewer", "channel_one", "text_hash", "text_full"):
        assert marker not in raw
    records = {str(event["event"]): event for event in _decoded_events(raw)}
    received = records["chat_message_received"]
    drops = records["message_dropped"]
    assert drops["reason"] == "blocked_word"
    assert drops["text_length"] == len(rejected)
    assert received["text_length"] == len(canary)
    assert received["platform"] == "twitch"
    message_id = received["message_id"]
    for event in (
        "synthesis_started",
        "synthesis_completed",
        "playback_started",
        "playback_completed",
    ):
        assert records[event]["message_id"] == message_id
    assert records["synthesis_completed"]["engine"] == "piper"
    duration = records["playback_completed"]["duration_ms"]
    assert isinstance(duration, (int, float))
    assert duration >= 0
    assert records["session_stopped"]["messages_processed"] == 1


def test_explicit_debug_text_still_excluded_from_shared_export(
    paths: UserDataPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "DEBUG")
    evt.reset_logging()
    source = evt.configure_logging(paths)
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file.write_text(
        json.dumps({"logging": {"log_full_text": True}}), encoding="utf-8"
    )
    phrase = "synthetic debug phrase"
    log = evt.get_logger("privacy", paths=paths)
    log.chat_message_received("twitch", phrase, 2, "local:2")
    (raw,) = _decoded_events(source.read_text(encoding="utf-8"))
    assert raw["text"] == phrase
    assert raw["text_full"] is True
    assert "channel" not in raw
    assert "user" not in raw
    assert "text_hash" not in raw
    export = tmp_path / "support.jsonl"
    assert export_diagnostics(source, export) == 1
    (shared,) = _decoded_events(export.read_text(encoding="utf-8"))
    assert shared == {
        "event": "chat_message_received",
        "level": "info",
        "platform": "twitch",
        "text_length": len(phrase),
        "queue_size": 2,
    }
