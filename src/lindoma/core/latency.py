"""Bounded, session-local speech timings without message identifiers or content."""

from __future__ import annotations

import math
import threading
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Literal

Stage = Literal[
    "intake", "turn_wait", "voice_load", "synthesis", "first_write", "intake_to_write", "playback"
]
SAMPLE_LIMIT = 256
_MAX_MS = 1e15


@dataclass(frozen=True)
class StageTiming:
    samples: int
    p50_ms: float
    p95_ms: float


@dataclass(frozen=True)
class LatencySnapshot:
    stages: dict[Stage, StageTiming]
    cancelled_turns: int
    removed_waiting: int


def _quantiles(values: list[float]) -> StageTiming:
    ordered = sorted(values)
    count = len(ordered)
    return StageTiming(
        count, ordered[math.ceil(count * 0.5) - 1], ordered[math.ceil(count * 0.95) - 1]
    )


class StreamLatency:
    """Only the latest observations per stage; no per-message history."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._samples: dict[Stage, deque[float]] = defaultdict(lambda: deque(maxlen=SAMPLE_LIMIT))
        self._cancelled = 0
        self._removed = 0

    def observe(self, stage: Stage, duration_ms: float) -> None:
        if not 0 <= duration_ms <= _MAX_MS:
            return
        with self._lock:
            self._samples[stage].append(duration_ms)

    def cancel_turn(self) -> None:
        with self._lock:
            self._cancelled += 1

    def remove_waiting(self) -> None:
        with self._lock:
            self._removed += 1

    def snapshot(self) -> LatencySnapshot:
        with self._lock:
            result: dict[Stage, list[float]] = {
                stage: list(values) for stage, values in self._samples.items()
            }
            cancelled = self._cancelled
            removed = self._removed
        summaries: dict[Stage, StageTiming] = {
            stage: _quantiles(values) for stage, values in result.items()
        }
        return LatencySnapshot(summaries, cancelled, removed)
