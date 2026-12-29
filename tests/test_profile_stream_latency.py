from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from lindoma.core.diagnostics import export_diagnostics

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from profile_stream_latency import (
    MAX_BYTES,
    MAX_LINE,
    MAX_RECORDS,
    Profile,
    Quantiles,
    percentiles,
    read_export,
    summarize,
)

ROOT = Path(__file__).resolve().parents[1]
CANARY = "private-fixture-do-not-copy"


def test_release_export_to_profile(tmp_path: Path) -> None:
    raw = tmp_path / "synthetic.log"
    export = tmp_path / "diagnostics.jsonl"
    rows = [
        {"event": "synthesis_completed", "engine": "piper", "duration_ms": 0.0, "user": CANARY},
        {"event": "synthesis_completed", "engine": CANARY, "duration_ms": 4, "message_id": CANARY},
        {"event": "voice_effect_completed", "duration_ms": 2, "path": CANARY},
        {"event": "playback_completed", "duration_ms": 7, "device": CANARY},
        {"event": "message_dropped", "reason": "stale", "text": CANARY},
        {"event": "message_dropped", "reason": "focus_filtered"},
        {"event": "message_dropped", "reason": "duplicate_grouped"},
        {"event": "message_dropped", "reason": CANARY},
        {"event": "system_health", "dropped_by_reason": {"stale": 7}},
    ]
    raw.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    assert export_diagnostics(raw, export) == len(rows)
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/profile_stream_latency.py"),
            str(export),
            "--phase",
            "warm",
        ],
        check=True,
        capture_output=True,
        timeout=30,
        text=True,
    )
    result = cast("Profile", json.loads(completed.stdout))
    assert CANARY not in completed.stdout + completed.stderr
    assert result["phase"] == "warm"
    assert result["drop_events_by_reason"] == {
        "stale": 1,
        "focus_filtered": 1,
        "duplicate_grouped": 1,
        "other": 1,
    }
    assert result["milliseconds"] == {
        "synthesis.piper": {"n": 1, "p50": 0, "p95": 0},
        "synthesis.unknown": {"n": 1, "p50": 4, "p95": 4},
        "voice_effect": {"n": 1, "p50": 2, "p95": 2},
        "playback": {"n": 1, "p50": 7, "p95": 7},
    }


def test_untrusted_fields_cannot_introduce_labels_or_values() -> None:
    invalid: list[object] = [float("inf"), float("nan"), -1, True, 10**50, CANARY, [], {}]
    rows: list[object] = [
        {"event": "synthesis_completed", "engine": CANARY, "duration_ms": value}
        for value in invalid
    ]
    rows.extend(
        [
            {"event": [CANARY]},
            {"event": CANARY, CANARY: 1},
            {"event": "message_dropped", "reason": [CANARY]},
        ]
    )
    result = summarize(rows)
    assert CANARY not in json.dumps(result)
    assert result["milliseconds"] == {}
    assert result["events_seen"] == {"message_dropped": 1, "synthesis_completed": len(invalid)}
    assert result["drop_events_by_reason"] == {"other": 1}


def test_rank_limits_and_missing_samples(tmp_path: Path) -> None:
    assert percentiles(list(map(float, range(1, 101)))) == {"n": 100, "p50": 50, "p95": 95}
    with pytest.raises(ValueError, match="no measurements"):
        percentiles([])
    with pytest.raises(ValueError, match="unknown phase"):
        summarize([], CANARY)
    with pytest.raises(ValueError, match="too many records"):
        summarize([None] * (MAX_RECORDS + 1))
    sample = tmp_path / "sample"
    sample.write_bytes(b" " * (MAX_LINE + 1))
    with pytest.raises(ValueError, match="input too large"):
        list(read_export(sample))
    sample.write_bytes((b" " * 1023 + b"\n") * (MAX_BYTES // 1024 + 1))
    with pytest.raises(ValueError, match="input too large"):
        list(read_export(sample))


def test_synthetic_session_cli(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/benchmark_stream_queue.py"),
            "--runs",
            "1",
            "--messages",
            "3",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    result = cast("dict[str, dict[str, Quantiles]]", json.loads(completed.stdout))
    phases = result["synthetic_intake_to_memory_sink_ms"]
    assert {name: sample["n"] for name, sample in phases.items()} == {
        "cold_first": 1,
        "warm_spaced": 3,
        "warm_burst": 3,
    }
    assert all(0 <= sample["p50"] <= sample["p95"] for sample in phases.values())
    assert not list(tmp_path.iterdir())
