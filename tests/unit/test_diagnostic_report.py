from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

from lindoma import __version__, build_info
from lindoma.core import diagnostic_reader as reader
from lindoma.core import diagnostics
from lindoma.core.language import use_language
from lindoma.ui.diagnostics_section import DiagnosticsSection
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Iterable

SESSION = "a" * 12
OTHER_SESSION = "b" * 12
MESSAGE = "d" * 8 + ":9001"
CANARY = "synthetic_private_value"


def _event(kind: str, millis: int, **fields: object) -> dict[str, object]:
    return {
        "event": kind,
        "ts": f"2026-12-01T00:00:00.{millis:03d}Z",
        "session_id": SESSION,
        "message_id": MESSAGE,
        "text": CANARY,
        "user": CANARY,
        "channel": CANARY,
        "detail": CANARY,
        "text_hash": CANARY,
        **fields,
    }


def _write(path: Path, rows: Iterable[MappingLike]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


MappingLike = dict[str, object]


def _read(path: Path) -> list[dict[str, object]]:
    return [
        cast("dict[str, object]", json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def test_rotations_order_and_safe_session_scoped_ordinals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = tmp_path / "BUILD_INFO.json"
    manifest.write_text(json.dumps({"commit": "f" * 40}), encoding="utf-8")
    monkeypatch.setattr(build_info, "BUILD_INFO", manifest)
    source = tmp_path / "runtime.log"
    _write(
        source.with_name("runtime.log.2"),
        [
            _event("session_started", 100),
            _event("chat_message_received", 150, queue_size=1),
        ],
    )
    _write(
        source.with_name("runtime.log.1"),
        [
            _event("synthesis_completed", 200, engine="piper", duration_ms=25),
            _event("playback_completed", 250, duration_ms=50),
            _event("session_stopped", 300),
        ],
    )
    _write(
        source,
        [
            _event("session_started", 600),
            _event("chat_message_received", 650),
            _event("message_dropped", 660, reason="stale"),
        ],
    )
    _write(source.with_name("runtime.log.6"), [_event("system_health", 0)])
    export = tmp_path / "out.jsonl"
    report = diagnostics.export_support_log(source, export)
    header, *rows = _read(export)
    assert header == report
    assert report["files_read"] == 3
    assert report["records"] == 8
    assert report["app_version"] == __version__
    assert report["build_id"] == "f" * 12
    assert report["log_status"] == "available"
    assert not report["records_trimmed"]
    assert [row["event"] for row in rows] == [
        "session_started",
        "chat_message_received",
        "synthesis_completed",
        "playback_completed",
        "session_stopped",
        "session_started",
        "chat_message_received",
        "message_dropped",
    ]
    assert [row.get("sequence") for row in rows] == [None, 1, 1, 1, None, None, 2, 2]
    assert [row["elapsed_ms"] for row in rows] == [0, 50, 100, 150, 200, 0, 50, 60]
    encoded = export.read_text(encoding="utf-8")
    for marker in (
        CANARY,
        SESSION,
        MESSAGE,
        MESSAGE.partition(":")[0],
        "9001",
        "2026-12-01",
        str(tmp_path),
    ):
        assert marker not in encoded


def test_timestamps_and_ids_fail_closed(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    _write(
        source,
        [
            _event("chat_message_received", 300),
            _event("synthesis_started", 200),
            _event("playback_completed", 310, session_id=OTHER_SESSION),
            _event("message_dropped", 320, session_id=OTHER_SESSION, message_id="raw account id"),
            _event("synthesis_failed", 330, session_id=OTHER_SESSION, ts="date"),
            _event("chat_message_received", 340, session_id="invalid"),
        ],
    )
    report_path = tmp_path / "report"
    diagnostics.export_support_log(source, report_path)
    _, first, rollback, switched, malformed_id, malformed_stamp, malformed_session = _read(
        report_path
    )
    assert first["sequence"] == rollback["sequence"] == 1
    assert "elapsed_ms" not in rollback
    assert switched["sequence"] == 2
    assert switched["elapsed_ms"] == 0
    assert "sequence" not in malformed_id
    assert "elapsed_ms" not in malformed_stamp
    assert "sequence" not in malformed_session
    assert "elapsed_ms" not in malformed_session


def test_incomplete_malformed_and_oversized_rows(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    valid = json.dumps(_event("playback_failed", 100, error_type="OSError")).encode() + b"\n"
    large = json.dumps(_event("system_health", 200, extra="x" * reader.RECORD_BYTES)).encode()
    source.write_bytes(valid + b"not JSON\n" + large + b"\n" + b'{"event":"system_health"}')
    export = tmp_path / "out"
    report = diagnostics.export_support_log(source, export)
    assert report["log_status"] == "partial"
    assert report["records"] == 1
    assert _read(export)[1]["error_type"] == "OSError"


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_unsafe_rotated_files_are_not_opened(tmp_path: Path, kind: str) -> None:
    source = tmp_path / "runtime.log"
    _write(source, [_event("chat_idle", 100)])
    target = tmp_path / "unrelated"
    _write(target, [_event("system_health", 200)])
    rotated = source.with_name("runtime.log.1")
    try:
        if kind == "symlink":
            rotated.symlink_to(target)
        elif kind == "hardlink":
            os.link(target, rotated)
        else:
            os.mkfifo(rotated)
    except (OSError, AttributeError):
        pytest.skip("links or pipes unavailable")
    export = tmp_path / "out"
    report = diagnostics.export_support_log(source, export)
    assert report["files_read"] == 1
    assert report["records"] == 1
    assert report["log_status"] == "partial"
    assert _read(export)[1]["event"] == "chat_idle"


@pytest.mark.parametrize(("files", "per_file", "width"), [(4, 2500, 336), (1, 15000, 339)])
def test_latest_events_are_contiguous_across_large_rotations(
    tmp_path: Path, files: int, per_file: int, width: int
) -> None:
    source = tmp_path / "runtime.log"
    for index in range(files):
        number = files - index - 1
        path = source.with_suffix(f".log.{number}") if number else source
        with path.open("wb") as stream:
            for ordinal in range(index * per_file, (index + 1) * per_file):
                event = {"event": "system_health", "messages_processed": ordinal, "user": CANARY}
                stream.write(json.dumps(event).encode().ljust(width - 1) + b"\n")

    output = tmp_path / "report.jsonl"
    header = diagnostics.export_support_log(source, output)
    total = files * per_file
    assert header["records"] == diagnostics._MAX_RECORDS
    assert header["files_read"] == files
    assert header["log_status"] == "available"
    assert header["records_trimmed"]
    _, *events = _read(output)
    assert [row["messages_processed"] for row in events] == list(
        range(total - diagnostics._MAX_RECORDS, total)
    )
    assert CANARY not in output.read_text(encoding="utf-8")


def test_actual_limits_for_all_rotations(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    for i in range(5, -1, -1):
        path = source.with_name(f"runtime.log.{i}") if i else source
        prefix = 10000 * (5 - i)
        with path.open("wb") as stream:
            stream.seek(reader.TAIL_BYTES * 3)
            stream.write(b"\n")
            for counter in range(reader.LINES_PER_FILE + 100):
                row = {"event": "system_health", "messages_processed": prefix + counter}
                stream.write((json.dumps(row) + "\n").encode())
    export = tmp_path / "report"
    report = diagnostics.export_support_log(source, export)
    assert report["files_read"] == 6
    assert report["records"] == diagnostics._MAX_RECORDS
    assert report["records_trimmed"]
    _, *rows = _read(export)
    expected = [40000 + counter for counter in range(201, 4196)]
    expected.extend(50000 + counter for counter in range(4196))
    assert [row["messages_processed"] for row in rows] == expected


def test_byte_clipped_rotation_does_not_splice_in_older_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(diagnostics, "MAX_BYTES", 256)
    source = tmp_path / "runtime.log"
    source.with_suffix(".log.2").write_bytes(b'{"event":"session_started"}\n')
    source.with_suffix(".log.1").write_bytes(b"x" * 300 + b'\n{"event":"system_health"}\n')
    source.write_bytes(b'{"event":"chat_idle"}\n')
    output = tmp_path / "report"
    header = diagnostics.export_support_log(source, output)
    assert header["records_trimmed"]
    assert [r["event"] for r in _read(output)] == [
        "diagnostic_report",
        "system_health",
        "chat_idle",
    ]


def test_missing_intermediate_rotation_marks_report_partial(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    _write(source.with_suffix(".log.2"), [_event("chat_idle", 100)])
    _write(source, [_event("session_stopped", 200)])
    report = diagnostics.export_support_log(source, tmp_path / "report")
    assert report["files_read"] == 2
    assert report["log_status"] == "partial"


def test_destination_and_no_source_fail_without_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "runtime.log"
    output = tmp_path / "report"
    with pytest.raises(FileNotFoundError):
        diagnostics.export_support_log(source, output)
    assert not output.exists()
    _write(source, [_event("system_health", 100)])
    original = source.read_bytes()
    output.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        diagnostics.export_support_log(source, output)
    reserved = source.with_name("runtime.log.3")
    with pytest.raises(FileExistsError):
        diagnostics.export_support_log(source, reserved)
    assert not reserved.exists()
    output.unlink()
    monkeypatch.setattr(diagnostics.os, "link", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        diagnostics.export_support_log(source, output)
    assert not output.exists()
    assert source.read_bytes() == original
    assert not list(tmp_path.glob(".lindoma-diagnostics-*"))


def test_cli_report_and_untrusted_build_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "BUILD_INFO.json"
    manifest.write_text(json.dumps({"commit": CANARY}), encoding="utf-8")
    monkeypatch.setattr(build_info, "BUILD_INFO", manifest)
    source = tmp_path / "runtime.log"
    _write(source.with_name("runtime.log.1"), [_event("system_health", 100)])
    output = tmp_path / "report"
    monkeypatch.setattr("sys.argv", ["diagnostics", str(source), str(output), "--report"])
    assert diagnostics.main() == 0
    header, row = _read(output)
    assert header["build_id"] == "unknown"
    assert header["log_status"] == "partial"
    assert row["event"] == "system_health"
    assert "Exported 1 events" in capsys.readouterr().out


def test_gui_exports_rotated_logs(tmp_path: Path) -> None:
    use_language("ru")
    source = current().log_dir / "runtime.log"
    source.parent.mkdir(parents=True, exist_ok=True)
    _write(source.with_name("runtime.log.1"), [_event("system_health", 100)])
    _write(source, [_event("chat_idle", 200)])
    section = DiagnosticsSection()
    output = tmp_path / "report.jsonl"
    section.export(output)
    assert "Отчёт сохранён, событий: 2" in section.status.text()
    assert _read(output)[0]["files_read"] == 2
    section.close()


def test_cli_report_and_profiler_preserve_partial_flag(tmp_path: Path) -> None:
    source = tmp_path / "runtime.log"
    _write(
        source.with_name("runtime.log.1"),
        [_event("synthesis_completed", 100, duration_ms=4, engine="piper")],
    )
    source.write_bytes(b"malformed\n")
    output = tmp_path / "report.jsonl"
    subprocess.run(
        [sys.executable, "-m", "lindoma.core.diagnostics", str(source), str(output), "--report"],
        check=True,
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=30,
    )
    script = Path(__file__).resolve().parents[2] / "scripts" / "profile_stream_latency.py"
    completed = subprocess.run(
        [sys.executable, str(script), str(output)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    profile = cast("dict[str, object]", json.loads(completed.stdout))
    assert profile["export_marked_incomplete"] is True
    assert profile["milliseconds"] == {"synthesis.piper": {"n": 1, "p50": 4, "p95": 4}}
