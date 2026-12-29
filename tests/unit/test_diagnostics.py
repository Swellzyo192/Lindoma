from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from lindoma.chat.twitch_session import SessionFailure
from lindoma.core import diagnostics
from lindoma.core.diagnostics import export_diagnostics

if TYPE_CHECKING:
    from pathlib import Path


def test_diagnostics_only_exports_allowlisted_telemetry(tmp_path):
    source = tmp_path / "runtime.log"
    source.write_text(
        json.dumps(
            {
                "event": "synthesis_failed",
                "level": "error",
                "error_type": "TimeoutError",
                "duration_ms": 24.5,
                "session_id": "session name",
                "message_id": "message name",
                "user": "person",
                "channel": "channel name",
                "text": "chat content",
                "text_hash": "fingerprint",
                "detail": "private path",
                "extra": {"token": "synthetic"},
                "fallback_to": "unrecognized value",
            }
        )
        + "\n"
        + json.dumps({"event": "non-public status text"})
        + "\n",
        encoding="utf-8",
    )
    export = tmp_path / "share.jsonl"
    assert export_diagnostics(source, export) == 1
    assert json.loads(export.read_text(encoding="utf-8")) == {
        "event": "synthesis_failed",
        "level": "error",
        "error_type": "TimeoutError",
        "duration_ms": 24.5,
    }


def test_diagnostics_does_not_replace_an_existing_file(tmp_path):
    source = tmp_path / "runtime.log"
    source.write_bytes(b'{"event":"system_health"}\n')
    with pytest.raises(FileExistsError):
        export_diagnostics(source, source)
    assert source.read_bytes() == b'{"event":"system_health"}\n'
    assert list(tmp_path.iterdir()) == [source]


def test_failed_connection_keeps_its_stage_and_code(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    failure = {
        "event": "connect_failed",
        "level": "error",
        "platform": "twitch",
        "stage": "subscribe",
        "error_type": SessionFailure.FORBIDDEN,
    }
    handler = {"event": "chat_handler_failed", "level": "error", "platform": "twitch"}
    lines = [failure | {"channel": "name"}, handler, handler | {"stage": "https://example.com"}]
    source.write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")
    export = tmp_path / "share.jsonl"
    export_diagnostics(source, export)
    exported = export.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in exported] == [failure, handler, handler]


@pytest.mark.parametrize(("files", "per_file", "width"), [(4, 2500, 336), (1, 15000, 339)])
def test_rotated_report_keeps_the_newest_contiguous_events(
    tmp_path: Path, files: int, per_file: int, width: int
) -> None:
    source = tmp_path / "runtime.log"
    for index in range(files):
        path = source if index == files - 1 else source.with_suffix(f".log.{files - index - 1}")
        with path.open("wb") as stream:
            for ordinal in range(index * per_file, (index + 1) * per_file):
                event = {
                    "event": "system_health",
                    "messages_processed": ordinal,
                    "user": "private-marker",
                    "text": "private-marker",
                    "text_hash": "private-marker",
                    "token": "private-marker",
                }
                stream.write(json.dumps(event).encode().ljust(width - 1) + b"\n")
    previous = {p: p.read_bytes() for p in tmp_path.iterdir()}
    target = tmp_path / "report.jsonl"
    total = files * per_file
    assert export_diagnostics(source, target) == 8191
    rows = target.read_text(encoding="utf-8").splitlines()
    assert [json.loads(row)["messages_processed"] for row in rows] == list(
        range(total - 8191, total)
    )
    assert "private-marker" not in target.read_text(encoding="utf-8")
    assert all(path.read_bytes() == data for path, data in previous.items())


def test_byte_clipped_rotation_is_not_spliced_onto_older_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(diagnostics, "MAX_BYTES", 256)
    source = tmp_path / "runtime.log"
    source.with_suffix(".log.2").write_bytes(b'{"event":"session_started"}\n')
    source.with_suffix(".log.1").write_bytes(b"x" * 300 + b'\n{"event":"system_health"}\n')
    source.write_bytes(b'{"event":"synthesis_failed"}\n')
    target = tmp_path / "report"
    assert export_diagnostics(source, target) == 2
    assert [
        json.loads(row)["event"] for row in target.read_text(encoding="utf-8").splitlines()
    ] == ["system_health", "synthesis_failed"]


@pytest.mark.parametrize("kind", ["missing", "symlink", "hardlink", "directory", "fifo"])
def test_rotation_gap_does_not_read_through_unsafe_files(tmp_path: Path, kind: str) -> None:
    source = tmp_path / "runtime.log"
    older = source.with_suffix(".log.2")
    older.write_bytes(b'{"event":"session_started"}\n')
    backup = source.with_suffix(".log.1")
    if kind == "symlink":
        try:
            backup.symlink_to(older)
        except OSError:
            pytest.skip("symlink not available")
    elif kind == "hardlink":
        backup.hardlink_to(older)
    elif kind == "directory":
        backup.mkdir()
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("FIFO not available")
        os.mkfifo(backup)
    source.write_bytes(b'{"event":"synthesis_failed"}\n')
    target = tmp_path / "report"
    assert export_diagnostics(source, target) == 1
    assert json.loads(target.read_text(encoding="utf-8")) == {"event": "synthesis_failed"}


def test_report_after_rotation_without_active_log(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    source.with_suffix(".log.1").write_bytes(b'{"event":"synthesis_failed"}\n')
    target = tmp_path / "report"
    assert export_diagnostics(source, target) == 1
    assert json.loads(target.read_text(encoding="utf-8")) == {"event": "synthesis_failed"}


def test_current_link_is_not_exported(tmp_path: Path) -> None:
    regular = tmp_path / "other.log"
    regular.write_bytes(b'{"event":"system_health"}\n')
    source = tmp_path / "runtime.log"
    try:
        source.symlink_to(regular)
    except OSError:
        pytest.skip("symlink not available")
    target = tmp_path / "report"
    with pytest.raises(OSError, match="unsafe log file"):
        export_diagnostics(source, target)
    assert not target.exists()


def test_only_five_rotations_are_read(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    for number in range(7):
        path = source.with_suffix(f".log.{number}") if number else source
        path.write_text(
            json.dumps({"event": "system_health", "messages_processed": 6 - number}),
            encoding="utf-8",
        )
    target = tmp_path / "report"
    assert export_diagnostics(source, target) == 6
    assert [
        json.loads(row)["messages_processed"]
        for row in target.read_text(encoding="utf-8").splitlines()
    ] == list(range(1, 7))


def test_invalid_and_oversized_records_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(diagnostics, "_MAX_LOG_LINE", 256)
    source = tmp_path / "runtime.log"
    source.with_suffix(".log.1").write_bytes(
        b'{"event":"session_started"}\n' + b"x" * 500 + b'\n{"event":"chat_idle"}\n'
    )
    source.write_bytes(b'broken\n{"event":"synthesis_failed"}')
    target = tmp_path / "report"
    assert export_diagnostics(source, target) == 3
    assert [
        json.loads(row)["event"] for row in target.read_text(encoding="utf-8").splitlines()
    ] == ["session_started", "chat_idle", "synthesis_failed"]
