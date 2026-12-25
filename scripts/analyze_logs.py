#!/usr/bin/env python3
"""Summarise a Lindoma ``runtime.log``.

The log is JSON Lines: one event per line. This script streams it and reports
what an E2E run needs to answer: did messages arrive, how slow was synthesis
and playback, what failed and why, how often did we reconnect, and is memory
climbing.

Usage::

    python scripts/analyze_logs.py ~/.config/lindoma/logs/runtime.log
    python scripts/analyze_logs.py ~/.config/lindoma/logs          # all *.log*
    python scripts/analyze_logs.py runtime.log --json

Exit code is always 0 for a successful read; a malformed line is counted and
skipped, because a log you cannot parse is itself the finding.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------


def iter_log_files(target: Path) -> list[Path]:
    """Resolve ``target`` into the log files to read, oldest first.

    A directory yields every ``runtime.log*`` (rotated backups included); a
    single file yields just itself.
    """
    if target.is_dir():
        files = [p for p in target.glob("runtime.log*") if p.is_file()]

        # Oldest first: runtime.log.5, .4, ... .1, then the live runtime.log.
        # Higher rotation index = older content, so the numbers sort descending
        # while the un-suffixed live file always goes last.
        def sort_key(p: Path) -> tuple[int, int]:
            suffix = p.name[len("runtime.log") :].lstrip(".")
            if suffix.isdigit():
                return (0, -int(suffix))
            return (1, 0)

        return sorted(files, key=sort_key)
    return [target]


def iter_events(files: Iterable[Path]) -> tuple[list[dict[str, Any]], int]:
    """Load events from ``files``; return ``(events, bad_line_count)``."""
    events: list[dict[str, Any]] = []
    bad = 0
    for path in files:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except (json.JSONDecodeError, ValueError):
                        bad += 1
                        continue
                    if isinstance(record, dict):
                        events.append(record)
                    else:
                        bad += 1
        except OSError:
            bad += 1
    return events, bad


# --------------------------------------------------------------------------
# statistics
# --------------------------------------------------------------------------


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..100). ``None`` for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (q / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[int(rank)])
    weight = rank - low
    return float(ordered[low] * (1 - weight) + ordered[high] * weight)


def _latency_block(values: list[float]) -> dict[str, Any]:
    return {
        "count": len(values),
        "p50": _round(percentile(values, 50)),
        "p95": _round(percentile(values, 95)),
        "p99": _round(percentile(values, 99)),
        "mean": _round(sum(values) / len(values)) if values else None,
        "max": _round(max(values)) if values else None,
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 2)


def _memory_trend(events: list[dict[str, Any]]) -> dict[str, Any]:
    """min/max/last plus a linear slope over the ``system_health`` samples.

    ``leak_suspected`` is a heuristic, deliberately crude: a positive slope of
    at least 0.5 MB per sample alongside a >10% rise from first to last sample.
    Health ticks are 60 s apart, so 0.5 MB/tick is ~30 MB/hour — enough to page
    someone, far below normal TTS churn.
    """
    samples = [
        float(e["memory_mb"])
        for e in events
        if e.get("event") == "system_health" and isinstance(e.get("memory_mb"), (int, float))
    ]
    if not samples:
        return {
            "samples": 0,
            "min": None,
            "max": None,
            "last": None,
            "slope_mb_per_sample": None,
            "leak_suspected": False,
        }
    n = len(samples)
    xs = list(range(n))
    mean_x = sum(xs) / n
    mean_y = sum(samples) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    slope = (
        0.0 if denom == 0 else sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, samples)) / denom
    )
    grew = samples[-1] > samples[0] * 1.10
    return {
        "samples": n,
        "min": _round(min(samples)),
        "max": _round(max(samples)),
        "last": _round(samples[-1]),
        "slope_mb_per_sample": _round(slope),
        "leak_suspected": bool(slope >= 0.5 and grew),
    }


def _elapsed_minutes(events: list[dict[str, Any]]) -> float | None:
    """Wall-clock span covered by the events, from their ISO timestamps."""
    from datetime import datetime

    stamps: list[datetime] = []
    for e in events:
        ts = e.get("ts")
        if not isinstance(ts, str):
            continue
        try:
            stamps.append(datetime.fromisoformat(ts.replace("Z", "+00:00")))
        except ValueError:
            continue
    if len(stamps) < 2:
        return None
    span = (max(stamps) - min(stamps)).total_seconds()
    return span / 60.0 if span > 0 else None


def summarize(events: list[dict[str, Any]], bad_lines: int = 0) -> dict[str, Any]:
    """Compute the full report as plain data (JSON-serialisable)."""
    counts = Counter(e.get("event", "unknown") for e in events)

    synth = [
        float(e["duration_ms"])
        for e in events
        if e.get("event") == "synthesis_completed"
        and not e.get("fallback")
        and isinstance(e.get("duration_ms"), (int, float))
    ]
    synth_fb = [
        float(e["duration_ms"])
        for e in events
        if e.get("event") == "synthesis_completed"
        and e.get("fallback")
        and isinstance(e.get("duration_ms"), (int, float))
    ]
    play = [
        float(e["duration_ms"])
        for e in events
        if e.get("event") == "playback_completed"
        and not e.get("fallback")
        and isinstance(e.get("duration_ms"), (int, float))
    ]
    play_fb = [
        float(e["duration_ms"])
        for e in events
        if e.get("event") == "playback_completed"
        and e.get("fallback")
        and isinstance(e.get("duration_ms"), (int, float))
    ]

    errors: Counter[str] = Counter()
    for e in events:
        if e.get("event") in {"synthesis_failed", "playback_failed", "voice_download_failed"}:
            kind = str(e.get("error_type") or "unknown")
            errors[f"{e['event']}:{kind}"] += 1

    reconnects = [e for e in events if e.get("event") == "reconnect_attempt"]
    reconnect_reasons = Counter(str(e.get("reason") or "unknown") for e in reconnects)

    # fallbacks = successful fallback synths (fallback:true on
    # synthesis_completed) PLUS final synthesis failures. A successful fallback
    # emits no synthesis_failed, so counting only failures missed every
    # recovered message.
    fallbacks = len(synth_fb) + sum(1 for e in events if e.get("event") == "synthesis_failed")

    # D1: every drop is its own line; reconcile received = dropped + synthesized.
    drops = [e for e in events if e.get("event") == "message_dropped"]
    dropped_by_reason = Counter(str(e.get("reason") or "unknown") for e in drops)
    synthesized = counts.get("synthesis_completed", 0)
    failed_final = sum(
        1 for e in events if e.get("event") in {"synthesis_failed", "playback_failed"}
    )
    messages = counts.get("chat_message_received", 0)
    # Match terminal dispositions to actual capture records, not aggregate
    # synthesis counts. A skipped *playing* clip has already been synthesized,
    # and failed synths emit both failure and drop records. Legacy unkeyed
    # filter drops occurred before capture and must never subtract from it.
    received_keys, played_keys, dropped_keys, failed_keys = set(), set(), set(), set()
    session = 0
    for event in events:
        kind = event.get("event")
        if kind == "session_started":
            session += 1
        mid = event.get("message_id")
        seq = event.get("sequence")
        if isinstance(mid, str) and mid:
            key = ("id", mid)
        elif type(seq) is int and seq > 0:
            # Sanitized JSONL strips persistent IDs; ordinals repeat per run.
            key = (session, seq)
        else:
            continue
        if kind == "chat_message_received":
            received_keys.add(key)
        elif kind == "playback_completed":
            played_keys.add(key)
        elif kind == "message_dropped":
            dropped_keys.add(key)
        elif kind in ("synthesis_failed", "playback_failed"):
            failed_keys.add(key)
    delivery = None
    if received_keys and len(received_keys) == messages:
        # Prefer observed successful playback, then explicit discard. A failure
        # on older logs may have no corresponding discard reason.
        played_keys &= received_keys
        dropped_keys = (dropped_keys & received_keys) - played_keys
        failed_keys = (failed_keys & received_keys) - played_keys - dropped_keys
        delivery = {
            "played": len(played_keys), "dropped": len(dropped_keys),
            "failed": len(failed_keys),
            "pending_or_unobserved": len(received_keys - played_keys - dropped_keys - failed_keys),
        }
    # Message age (received -> synthesis_completed) joined by message_id:
    # proves the stale-skip policy bounds end-to-end latency.
    from datetime import datetime

    def _ts_ms(e: dict[str, Any]) -> float | None:
        raw = e.get("ts")
        if not isinstance(raw, str):
            return None
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp() * 1000.0
        except ValueError:
            return None

    received_at: dict[str, float] = {}
    for e in events:
        if e.get("event") == "chat_message_received" and e.get("message_id"):
            t = _ts_ms(e)
            if t is not None:
                received_at[str(e["message_id"])] = t
    # age_at_dequeue = received -> synthesis_started (queue wait);
    # total_latency   = received -> synthesis_completed (queue wait + synth).
    ages_dequeue = []
    ages_total = []
    started_at: dict[str, float] = {}
    for e in events:
        if e.get("event") == "synthesis_started" and e.get("message_id"):
            t = _ts_ms(e)
            if t is not None:
                started_at[str(e["message_id"])] = t
        if e.get("event") == "synthesis_completed" and e.get("message_id"):
            mid = str(e["message_id"])
            t0 = received_at.get(mid)
            t1 = _ts_ms(e)
            if t0 is not None and t1 is not None:
                ages_total.append(t1 - t0)
                ts = started_at.get(mid)
                if ts is not None:
                    ages_dequeue.append(ts - t0)

    elapsed = _elapsed_minutes(events)
    # A span of a few milliseconds would extrapolate to an absurd rate
    # (7 events in 0.0001 min = 60000/min); below a second, don't report one.
    rate = (messages / elapsed) if elapsed and elapsed >= (1.0 / 60.0) else None

    return {
        "events_total": len(events),
        "bad_lines": bad_lines,
        "counts": dict(sorted(counts.items())),
        "messages": messages,
        "delivery_by_capture": delivery,
        "messages_per_minute": _round(rate),
        "elapsed_minutes": _round(elapsed),
        "synthesis_latency_ms": _latency_block(synth),
        "synthesis_latency_fallback_ms": _latency_block(synth_fb),
        "age_at_dequeue_ms": _latency_block(ages_dequeue),
        "total_latency_ms": _latency_block(ages_total),
        "playback_latency_ms": _latency_block(play),
        "playback_latency_fallback_ms": _latency_block(play_fb),
        "errors": dict(sorted(errors.items())),
        "error_rate": _round(sum(errors.values()) / max(1, len(synth)) if synth else None),
        "reconnects": len(reconnects),
        "reconnect_reasons": dict(sorted(reconnect_reasons.items())),
        "fallbacks": fallbacks,
        "dropped": len(drops),
        "dropped_by_reason": dict(sorted(dropped_by_reason.items())),
        "synthesized": synthesized,
        "failed_final": failed_final,
        "memory": _memory_trend(events),
    }


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------


def _fmt(value: Any, unit: str = "") -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.2f}{unit}"
    return f"{value}{unit}"


def render_text(report: dict[str, Any]) -> str:
    """Human-readable report."""
    lines = [
        "=== Lindoma runtime log summary ===",
        f"events: {report['events_total']}   bad lines: {report['bad_lines']}",
        f"messages: {report['messages']}   "
        f"rate: {_fmt(report['messages_per_minute'], ' msg/min')}   "
        f"span: {_fmt(report['elapsed_minutes'], ' min')}",
        "",
        "synthesis latency (ms): "
        f"p50 {_fmt(report['synthesis_latency_ms']['p50'])}  "
        f"p95 {_fmt(report['synthesis_latency_ms']['p95'])}  "
        f"p99 {_fmt(report['synthesis_latency_ms']['p99'])}  "
        f"n={report['synthesis_latency_ms']['count']}",
        "age_at_dequeue (ms):  "
        f"p50 {_fmt(report['age_at_dequeue_ms']['p50'])}  "
        f"p95 {_fmt(report['age_at_dequeue_ms']['p95'])}  "
        f"n={report['age_at_dequeue_ms']['count']}",
        "total_latency (ms):   "
        f"p50 {_fmt(report['total_latency_ms']['p50'])}  "
        f"p95 {_fmt(report['total_latency_ms']['p95'])}  "
        f"n={report['total_latency_ms']['count']}",
        "playback latency (ms):  "
        f"p50 {_fmt(report['playback_latency_ms']['p50'])}  "
        f"p95 {_fmt(report['playback_latency_ms']['p95'])}  "
        f"p99 {_fmt(report['playback_latency_ms']['p99'])}  "
        f"n={report['playback_latency_ms']['count']}",
    ]
    if report["synthesis_latency_fallback_ms"]["count"]:
        fb = report["synthesis_latency_fallback_ms"]
        lines.append(
            "synthesis latency FALLBACK (ms): "
            f"p50 {_fmt(fb['p50'])}  p95 {_fmt(fb['p95'])}  n={fb['count']}"
        )
    if report["playback_latency_fallback_ms"]["count"]:
        fb = report["playback_latency_fallback_ms"]
        lines.append(
            "playback latency FALLBACK (ms):  "
            f"p50 {_fmt(fb['p50'])}  p95 {_fmt(fb['p95'])}  n={fb['count']}"
        )
    lines += [
        f"errors: {sum(report['errors'].values())} (rate {_fmt(report['error_rate'])})",
    ]
    for kind, count in report["errors"].items():
        lines.append(f"  {kind}: {count}")
    lines.append(f"reconnects: {report['reconnects']} {report['reconnect_reasons'] or ''}".rstrip())
    lines.append(f"fallbacks: {report['fallbacks']}")
    lines.append(
        f"dropped: {report['dropped']} {report['dropped_by_reason'] or ''}".rstrip()
    )
    delivery = report.get("delivery_by_capture")
    if delivery is not None:
        lines.append(
            f"accounting: received {report['messages']} = played {delivery['played']} "
            f"+ dropped {delivery['dropped']} + failed {delivery['failed']} "
            f"+ in-flight/unprocessed {delivery['pending_or_unobserved']}"
        )
    else:
        queued = sum(report['dropped_by_reason'].get(k, 0) for k in ('queue_full', 'stale'))
        lines.append(
            f"legacy approximate accounting: received {report['messages']} = queued-dropped {queued}"
            f" + synthesized {report['synthesized']} + failed_final {report['failed_final']}"
            f" + in-flight/unprocessed {report['messages'] - queued - report['synthesized'] - report['failed_final']}"
        )
    mem = report["memory"]
    lines.append(
        "memory (MB): "
        f"min {_fmt(mem['min'])}  max {_fmt(mem['max'])}  last {_fmt(mem['last'])}  "
        f"slope {_fmt(mem['slope_mb_per_sample'], ' /sample')}  "
        f"samples {mem['samples']}"
    )
    if mem["leak_suspected"]:
        lines.append("  ! memory trend looks like a leak")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarise a Lindoma runtime.log")
    parser.add_argument(
        "path",
        nargs="?",
        default=None,
        help="runtime.log file or the logs directory (default: profile log dir)",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    target: Path
    if args.path:
        target = Path(args.path).expanduser()
    else:
        from lindoma.user_paths import UserDataPaths

        target = UserDataPaths().log_dir

    if not target.exists():
        print(f"no such file or directory: {target}", file=sys.stderr)
        return 0

    files = iter_log_files(target)
    events, bad = iter_events(files)
    report = summarize(events, bad)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
