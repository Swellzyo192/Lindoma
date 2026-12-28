"""Summarize one local 0.5.4 diagnostic export without copying identifiers or free text."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

PHASES = ("cold", "warm", "unspecified")
EVENTS = (
    "chat_message_received",
    "message_dropped",
    "synthesis_completed",
    "synthesis_failed",
    "playback_completed",
    "playback_failed",
    "voice_effect_completed",
    "voice_effect_failed",
)
ENGINES = ("silero", "silero_cis", "piper", "kokoro", "kokoro_ru", "edge")
DROP_REASONS = (
    "stale",
    "cleared",
    "skipped",
    "queue_full",
    "duplicate_grouped",
    "focus_filtered",
    "filter",
    "cooldown",
    "link",
    "blocked_word",
    "blocked_preset",
    "replacement_invalid",
    "no_speech",
    "no_alphanumeric",
    "unreadable",
    "expanded_length",
    "input_length",
)
MAX_MS = 1e15
MAX_LINE = 1024**2
MAX_BYTES = 8 * MAX_LINE
MAX_RECORDS = 8192


class Quantiles(TypedDict):
    n: int
    p50: float
    p95: float


def percentiles(values: list[float]) -> Quantiles:
    if not values:
        message = "no measurements"
        raise ValueError(message)
    ordered = sorted(values)
    count = len(ordered)
    return {
        "n": count,
        "p50": ordered[math.ceil(0.50 * count) - 1],
        "p95": ordered[math.ceil(0.95 * count) - 1],
    }


class Profile(TypedDict):
    phase: str
    export_marked_incomplete: bool
    events_seen: dict[str, int]
    drop_events_by_reason: dict[str, int]
    milliseconds: dict[str, Quantiles]


def _stage(event: str, row: dict[str, object]) -> str | None:
    if event == "synthesis_completed":
        engine = row.get("engine")
        name = engine if isinstance(engine, str) and engine in ENGINES else "unknown"
        return f"synthesis.{name}"
    if event in ("voice_effect_completed", "playback_completed"):
        return event.removesuffix("_completed")
    return None


def summarize(rows: Iterable[object], phase: str = "unspecified") -> Profile:
    if phase not in PHASES:
        message = "unknown phase"
        raise ValueError(message)
    samples: dict[str, list[float]] = defaultdict(list)
    events: Counter[str] = Counter()
    drops: Counter[str] = Counter()
    incomplete = False
    for pos, entry in enumerate(rows):
        if pos >= MAX_RECORDS:
            message = "too many records"
            raise ValueError(message)
        if isinstance(entry, dict):
            row = cast("dict[str, object]", entry)
            if row.get("event") == "diagnostic_report":
                incomplete |= (
                    row.get("records_trimmed") is True or row.get("log_status") != "available"
                )
            _collect(row, samples, events, drops)
    return {
        "phase": phase,
        "export_marked_incomplete": incomplete,
        "events_seen": dict(events),
        "drop_events_by_reason": dict(drops),
        "milliseconds": {stage: percentiles(values) for stage, values in samples.items()},
    }


def _collect(
    row: dict[str, object],
    samples: dict[str, list[float]],
    events: Counter[str],
    drops: Counter[str],
) -> None:
    event = row.get("event")
    if not isinstance(event, str) or event not in EVENTS:
        return
    events[event] += 1
    if event == "message_dropped":
        reason = row.get("reason")
        drops[reason if isinstance(reason, str) and reason in DROP_REASONS else "other"] += 1
    stage = _stage(event, row)
    value = row.get("duration_ms")
    if (
        stage
        and isinstance(value, (float, int))
        and not isinstance(value, bool)
        and 0 <= value <= MAX_MS
    ):
        samples[stage].append(float(value))


def read_export(path: Path) -> Iterator[object]:
    with path.open("rb") as source:
        size = 0
        while raw := source.readline(MAX_LINE + 1):
            size += len(raw)
            if len(raw) > MAX_LINE or size > MAX_BYTES:
                message = "input too large"
                raise ValueError(message)
            if raw.strip():
                yield json.loads(raw)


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
