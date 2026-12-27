from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.profile_stream_latency import percentiles, read_export, summarize

ROOT = Path(__file__).resolve().parents[1]


class LatencyProfile(unittest.TestCase):
    def test_empirical_rank(self) -> None:
        self.assertEqual(percentiles([float(i) for i in range(100, 0, -1)]), {"n": 100, "p50": 50, "p95": 95})

    def test_privacy_and_missing_observations(self) -> None:
        secret = "fixture-private-token"
        result = summarize([
            {"event": "diagnostic_report", "records_trimmed": True},
            {"event": "stream_timing", "engine": "silero", "latency_ms": 0, "synthesis_ms": True,
             "first_write_ms": float("nan"), "rvc_ms": -5, "audio_open_ms": float("inf"), "user": secret},
            {"event": "stream_timing", "engine": secret, "synthesis_ms": 3, "message_id": secret},
            {"event": "message_dropped", "reason": secret},
            {"event": "message_dropped", "reason": "stale", "text": secret},
            {"event": "system_health", "dropped_by_reason": {"stale": 99}},
            {"event": "silero_prepare_stage", "engine": "silero", "stage": "model_load", "outcome": "ok", "duration_ms": 12},
            {"event": "manual_tts_stage", "engine": "silero", "stage": "first_write", "outcome": "ok", "duration_ms": 99},
            {"event": "manual_tts_stage", "stage": secret, "outcome": "ok", "duration_ms": 5},
            {"event": "manual_tts_stage", "stage": "plugin", "outcome": "cancelled", "duration_ms": 5},
            {"event": "playback_completed", "duration_ms": 4},
        ], "cold")
        self.assertNotIn(secret, json.dumps(result))
        self.assertTrue(result["export_marked_incomplete"])
        self.assertEqual(result["drop_events_by_reason"], {"other": 1, "stale": 1})
        self.assertEqual(result["milliseconds"], {
            "stream.silero.latency_ms": {"n": 1, "p50": 0., "p95": 0.},
            "stream.unknown.synthesis_ms": {"n": 1, "p50": 3., "p95": 3.},
            "prepare.silero.model_load_ms": {"n": 1, "p50": 12., "p95": 12.},
            "manual.silero.first_write_ms": {"n": 1, "p50": 99., "p95": 99.},
            "playback.completed_ms": {"n": 1, "p50": 4., "p95": 4.},
        })

    def test_input_limits(self) -> None:
        with self.assertRaises(ValueError):
            summarize([None] * 8194)
        with self.assertRaises(ValueError):
            summarize([], "not-an-operator-phase")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.jsonl"
            path.write_bytes(b'{"event":"stream_timing","latency_ms":2}\n')
            self.assertIn("stream.unknown.latency_ms", summarize(read_export(path))["milliseconds"])
            path.write_bytes(b" " * (1024**2 + 1))
            with self.assertRaises(ValueError):
                list(read_export(path))

    def test_runtime_benchmark_smoke(self) -> None:
        result = subprocess.run([sys.executable, str(ROOT / "scripts/benchmark_stream_queue.py"),
                                 "--runs", "1", "--messages", "3"], check=True, capture_output=True, timeout=30)
        summary = json.loads(result.stdout)
        for phase, n in (("cold_first", 1), ("warm_spaced", 3), ("warm_burst", 3)):
            profile = summary[phase]
            self.assertEqual(profile["events_seen"]["chat_message_received"], n)
            self.assertEqual(profile["events_seen"]["playback_completed"], n)
            self.assertEqual(profile["milliseconds"]["stream.unknown.latency_ms"]["n"], n)
            self.assertEqual(profile["drop_events_by_reason"], {})
