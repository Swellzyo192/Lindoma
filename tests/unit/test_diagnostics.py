from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from lindoma.chat.twitch_session import SessionFailure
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
