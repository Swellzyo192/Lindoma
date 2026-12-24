"""Tests for scripts/analyze_logs.py against a synthetic log."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import analyze_logs  # noqa: E402


def _event(**fields) -> dict:
    fields.setdefault("session_id", "abc123def456")
    return fields


def write_log(tmp_path: Path, events: list[dict]) -> Path:
    path = tmp_path / "runtime.log"
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        fh.write("not json at all\n")
    return path


def build_events() -> list[dict]:
    events: list[dict] = []
    # 4 messages at 0/60/120/180 s -> 3 minute span, 1.33 msg/min
    for i, ts in enumerate(
        [
            "2026-12-12T10:00:00.000Z",
            "2026-12-12T10:01:00.000Z",
            "2026-12-12T10:02:00.000Z",
            "2026-12-12T10:03:00.000Z",
        ]
    ):
        events.append(
            _event(
                ts=ts,
                event="chat_message_received",
                platform="twitch",
                channel="c",
                user=f"u{i}",
                text_hash="0" * 12,
                text_length=10,
                queue_size=i,
            )
        )
    # synthesis latencies: 100, 200, 300, 400 -> p50 ~250
    for ms in (100, 200, 300, 400):
        events.append(
            _event(
                event="synthesis_completed",
                engine="piper",
                voice_id="v",
                duration_ms=ms,
                audio_bytes=1000,
            )
        )
    # playback latencies: 10, 20
    for ms in (10, 20):
        events.append(_event(event="playback_completed", duration_ms=ms, device="default"))
    # one synthesis failure WITH fallback, one playback failure
    events.append(_event(event="synthesis_failed", error_type="ValueError", fallback_to="piper"))
    events.append(_event(event="playback_failed", error_type="OSError"))
    # reconnects
    events.append(
        _event(
            event="reconnect_attempt",
            platform="twitch",
            attempt=1,
            reason="TimeoutError",
            backoff_s=2.0,
        )
    )
    events.append(
        _event(
            event="reconnect_attempt",
            platform="twitch",
            attempt=2,
            reason="TimeoutError",
            backoff_s=4.0,
        )
    )
    # health samples climbing 100 -> 120 MB over 3 samples
    for mb in (100.0, 110.0, 120.0):
        events.append(
            _event(
                event="system_health",
                memory_mb=mb,
                cpu_percent=1.0,
                queue_size=0,
                messages_processed=1,
                uptime_s=60.0,
            )
        )
    return events


def test_summary_metrics(tmp_path: Path):
    events, bad = analyze_logs.iter_events([write_log(tmp_path, build_events())])
    assert bad == 1

    report = analyze_logs.summarize(events, bad)
    assert report["messages"] == 4
    assert report["bad_lines"] == 1
    assert report["elapsed_minutes"] == pytest.approx(3.0, abs=0.01)
    assert report["messages_per_minute"] == pytest.approx(4 / 3, abs=0.01)

    synth = report["synthesis_latency_ms"]
    assert synth["count"] == 4
    assert synth["p50"] == pytest.approx(250.0, abs=1.0)
    assert synth["max"] == 400

    play = report["playback_latency_ms"]
    assert play["count"] == 2 and play["p50"] == pytest.approx(15.0, abs=0.5)

    assert report["fallbacks"] == 1
    assert report["reconnects"] == 2
    assert report["reconnect_reasons"] == {"TimeoutError": 2}
    assert report["errors"]["synthesis_failed:ValueError"] == 1
    assert report["errors"]["playback_failed:OSError"] == 1

    mem = report["memory"]
    assert mem["min"] == 100.0 and mem["max"] == 120.0 and mem["last"] == 120.0
    assert mem["slope_mb_per_sample"] == pytest.approx(10.0, abs=0.01)
    assert mem["leak_suspected"] is True


def test_percentile_nearest_rank():
    assert analyze_logs.percentile([], 50) is None
    assert analyze_logs.percentile([5], 99) == 5
    assert analyze_logs.percentile([1, 2, 3, 4], 50) == pytest.approx(2.5)
    assert analyze_logs.percentile(list(range(1, 101)), 95) == pytest.approx(95.05, abs=0.1)


def test_main_json_exit_zero(tmp_path: Path, capsys):
    path = write_log(tmp_path, build_events())
    assert analyze_logs.main([str(path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["messages"] == 4


def test_main_text_output(tmp_path: Path, capsys):
    path = write_log(tmp_path, build_events())
    assert analyze_logs.main([str(path)]) == 0
    text = capsys.readouterr().out
    assert "synthesis latency" in text
    assert "leak" in text


def test_directory_input_reads_rotated_files(tmp_path: Path):
    write_log(tmp_path, build_events())
    (tmp_path / "runtime.log.1").write_text(
        json.dumps(
            _event(
                event="chat_message_received",
                platform="twitch",
                channel="c",
                user="old",
                text_hash="1" * 12,
                text_length=5,
                queue_size=0,
            )
        )
        + "\n",
        encoding="utf-8",
    )
    files = analyze_logs.iter_log_files(tmp_path)
    assert [f.name for f in files] == ["runtime.log.1", "runtime.log"]
    events, _bad = analyze_logs.iter_events(files)
    assert sum(1 for e in events if e["event"] == "chat_message_received") == 5


def test_missing_path_is_not_an_error(tmp_path: Path):
    assert analyze_logs.main([str(tmp_path / "nope.log")]) == 0


def test_empty_log(tmp_path: Path):
    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    events, bad = analyze_logs.iter_events([empty])
    report = analyze_logs.summarize(events, bad)
    assert report["messages"] == 0
    assert report["synthesis_latency_ms"]["p50"] is None
    assert report["memory"]["leak_suspected"] is False


# --- part 3: D1 drop line and accounting ------------------------------------


def test_drops_and_accounting_in_report(tmp_path: Path):
    write_log(
        tmp_path,
        [
            _event(
                event="chat_message_received",
                platform="twitch",
                channel="c",
                user="a",
                text_hash="1" * 12,
                text_length=3,
                queue_size=1,
            ),
            _event(
                event="chat_message_received",
                platform="twitch",
                channel="c",
                user="b",
                text_hash="2" * 12,
                text_length=4,
                queue_size=2,
            ),
            _event(
                event="message_dropped",
                reason="queue_full",
                user="b",
                text_hash="2" * 12,
                text_length=4,
                queue_size=1,
            ),
            _event(
                event="message_dropped",
                reason="filter",
                user="c",
                text_hash="3" * 12,
                text_length=2,
                queue_size=1,
            ),
            _event(event="synthesis_completed", duration_ms=10, engine="edge", voice="v"),
        ],
    )
    events, bad = analyze_logs.iter_events(analyze_logs.iter_log_files(tmp_path))
    report = analyze_logs.summarize(events, bad)
    assert report["dropped"] == 2
    assert report["dropped_by_reason"] == {"filter": 1, "queue_full": 1}
    assert report["synthesized"] == 1
    text = analyze_logs.render_text(report)
    assert "dropped: 2" in text
    assert "accounting: received 2" in text


def test_accounting_ignores_filter_drops(tmp_path: Path):
    # filter/cooldown drops happen BEFORE the queue, so they must not be
    # subtracted from `received`; only queue_full drops were ever received.
    events: list[dict] = []
    for i in range(10):
        events.append(
            _event(
                ts="2026-12-12T10:00:00.000Z",
                event="chat_message_received",
                platform="twitch",
                channel="c",
                user=f"u{i}",
                text_hash="0" * 12,
                text_length=5,
                queue_size=i,
            )
        )
    for _ in range(3):
        events.append(
            _event(
                event="message_dropped",
                reason="filter",
                user="x",
                text_hash="f" * 12,
                text_length=5,
            )
        )
    for _ in range(2):
        events.append(
            _event(
                event="message_dropped",
                reason="queue_full",
                user="y",
                text_hash="q" * 12,
                text_length=5,
            )
        )
    for _ in range(1):
        events.append(
            _event(
                event="message_dropped", reason="stale", user="z", text_hash="s" * 12, text_length=5
            )
        )
    for _ in range(5):
        events.append(
            _event(
                event="synthesis_completed",
                engine="edge",
                voice_id="v",
                duration_ms=100,
                audio_bytes=10,
            )
        )
    report = analyze_logs.summarize(events, 0)
    assert report["messages"] == 10
    # in-flight = received - queue drops (queue_full + stale) - synthesized
    #            - failed = 10 - 2 - 1 - 5 - 0 = 2
    text = analyze_logs.render_text(report)
    assert "in-flight/unprocessed 2" in text


def test_fallbacks_metric_counts_successful_fallbacks(tmp_path: Path):
    # A successful fallback emits synthesis_completed{fallback:true} and NO
    # synthesis_failed — it must still count towards `fallbacks`.
    events = [
        _event(
            event="synthesis_completed",
            engine="piper",
            voice_id="v",
            duration_ms=100,
            audio_bytes=10,
            fallback=True,
        ),
        _event(
            event="synthesis_completed",
            engine="edge",
            voice_id="v",
            duration_ms=100,
            audio_bytes=10,
        ),
    ]
    report = analyze_logs.summarize(events, 0)
    assert report["fallbacks"] == 1  # successful fallback, no synthesis_failed

    # A final synthesis failure adds one more.
    events.append(
        _event(
            event="synthesis_failed", error_type="OSError", engine="edge", detail="OSError: down"
        )
    )
    report = analyze_logs.summarize(events, 0)
    assert report["fallbacks"] == 2


def test_message_age_joined_by_message_id(tmp_path: Path):
    base = "2026-12-12T10:00:00.000Z"
    events = [
        _event(
            ts=base,
            event="chat_message_received",
            platform="twitch",
            channel="c",
            user="u",
            text_hash="a" * 12,
            text_length=5,
            queue_size=1,
            message_id="s:1",
        ),
        _event(
            ts="2026-12-12T10:00:02.000Z",
            event="synthesis_started",
            engine="edge",
            voice_id="v",
            message_id="s:1",
        ),
        _event(
            ts="2026-12-12T10:00:02.500Z",
            event="synthesis_completed",
            engine="edge",
            voice_id="v",
            duration_ms=100,
            audio_bytes=10,
            message_id="s:1",
        ),
    ]
    report = analyze_logs.summarize(events, 0)
    # age_at_dequeue = started - received = 2.0s; total = completed - received = 2.5s
    assert report["age_at_dequeue_ms"]["count"] == 1
    assert report["age_at_dequeue_ms"]["p95"] == 2000.0
    assert report["total_latency_ms"]["count"] == 1
    assert report["total_latency_ms"]["p95"] == 2500.0
