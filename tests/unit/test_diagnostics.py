import json

import pytest

from lindoma.core.diagnostics import export_diagnostics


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
