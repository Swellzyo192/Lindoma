"""Aggregate a single controlled run's exported diagnostics JSONL; never copy event payloads.

--phase labels the operator's run, not a cache-state inference. Stream timing is
emitted for completed playback only. Its latency_ms measures local intake to
first accepted write, NOT audible onset. Stage timings overlap; never add them.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path

STREAM = ("queue_wait_ms", "synthesis_ms", "rvc_ms", "audio_open_ms", "first_write_ms", "latency_ms", "gap_ms")
PREP = ("hardware_plan", "integrity", "worker_spawn", "model_load", "gpu_probe", "warm_probe", "total")
MANUAL = ("prepare", "engine_ready", "synthesis", "plugin", "request_to_play", "first_write", "playback_return")
ENGINES = ("silero", "kokoro", "piper", "edge")
EVENTS = ("chat_message_received", "message_dropped", "synthesis_failed", "playback_failed",
          "stream_timing", "playback_completed")
DROP_REASONS = ("queue_full", "stale", "skipped", "cleared", "stopped", "duplicate_grouped", "blocked_word", "blocked_preset",
                "link", "cooldown", "empty", "no_alphanumeric", "unsupported_text", "input_too_long",
                "replacement_invalid", "synthesis_failed", "playback_failed", "processing_failed")
PHASES = ("unspecified", "cold", "warm")


def percentiles(values: list[float]) -> dict[str, int | float]:
    """Nearest-rank empirical percentiles; always publish sample size."""
    ordered = sorted(values)
    return {"n": len(ordered), "p50": ordered[math.ceil(.50 * len(ordered)) - 1],
            "p95": ordered[math.ceil(.95 * len(ordered)) - 1]}


def summarize(rows: Iterable[object], phase: str = "unspecified") -> dict[str, object]:
    if phase not in PHASES:
        raise ValueError("unknown phase")
    samples: dict[str, list[float]] = defaultdict(list)
    counts: Counter[str] = Counter()
    drops: Counter[str] = Counter()
    partial = False
    for index, row in enumerate(rows):
        if index >= 8193:  # GUI exporter: header plus up to 8192 records.
            raise ValueError("too many diagnostic records; analyze one run at a time")
        if not isinstance(row, dict):
            continue
        event = row.get("event")
        if event == "diagnostic_report":
            partial |= row.get("records_trimmed") is True or row.get("log_status") in ("partial", "no_logs")
        if event in EVENTS:
            counts[event] += 1
        if event == "message_dropped":
            reason = row.get("reason")
            drops[reason if reason in DROP_REASONS else "other"] += 1
        engine = row.get("engine")
        engine = engine if engine in ENGINES else "unknown"
        if event == "stream_timing":
            fields = [(f"stream.{engine}.{k}", row.get(k)) for k in STREAM]
        elif event == "playback_completed":
            fields = [("playback.completed_ms", row.get("duration_ms"))]
        elif event in ("silero_prepare_stage", "manual_tts_stage") and row.get("outcome") == "ok":
            stages = PREP if event == "silero_prepare_stage" else MANUAL
            stage = row.get("stage")
            if stage not in stages:
                continue
            prefix = "prepare" if event == "silero_prepare_stage" else "manual"
            fields = [(f"{prefix}.{engine}.{stage}_ms", row.get("duration_ms"))]
        else:
            continue
        for key, value in fields:
            if type(value) in (int, float) and 0 <= value <= 1e15:
                samples[key].append(float(value))
    return {"phase": phase, "export_marked_incomplete": partial, "events_seen": dict(counts),
            "drop_events_by_reason": dict(drops),
            "milliseconds": {stage: percentiles(samples[stage]) for stage in sorted(samples)}}


def read_export(path: Path) -> Iterable[object]:
    with path.open("rb") as src:
        total = 0
        while line := src.readline(1024 * 1024 + 1):
            total += len(line)
            if len(line) > 1024 * 1024 or total > 8 * 1024 * 1024:
                raise ValueError("diagnostic export exceeds size limit")
            if line.strip():
                yield json.loads(line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--phase", choices=PHASES, default="unspecified")
    args = parser.parse_args()
    try:
        result = summarize(read_export(args.export), args.phase)
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "Cannot read a bounded diagnostic JSONL export.\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
