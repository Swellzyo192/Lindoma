"""Dense synthetic #107 intake and first accepted memory-sink write experiment."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from benchmark_stream_queue import Metrics, SyntheticEngine
from lindoma.chat.listeners import ChatMessage
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import StreamOptions
from lindoma.user_paths import UserDataPaths, apply_user_paths
from profile_stream_latency import percentiles, summarize


async def run(count: int, enabled: bool, distinct: bool) -> tuple[list[dict[str, object]], list[float]]:
    engine, logger = SyntheticEngine(False), Metrics()
    def play(block: bytes, volume: float) -> None:
        time.sleep(.001)
        controller._first_block()
        time.sleep(.003)
    controller = SimpleModeController(engines={"piper": engine}, player=play,
                                      filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0))
    controller.options = StreamOptions(group_duplicates=enabled)
    controller._log = logger
    queue: asyncio.Queue[tuple[str, str, str, float] | None] = asyncio.Queue(maxsize=count + 1)
    deliver = controller._make_handler(queue)
    intake = []
    for index in range(count):
        message = ChatMessage(f"viewer{index}", f"синтетическое сообщение {index}" if distinct else
                              "синтетическая фраза", datetime(2000, 1, 1, tzinfo=timezone.utc), "twitch")
        started = time.perf_counter()
        deliver(message)
        intake.append((time.perf_counter() - started) * 1000)
    queue.put_nowait(None)
    played = await controller._worker(queue, controller._voice_id, asyncio.Event())
    if played + sum(controller.drop_counts.values()) != count:
        raise RuntimeError("unaccounted synthetic arrival")
    return logger.rows, intake


async def benchmark(count: int, repetitions: int) -> dict[str, object]:
    results: dict[str, object] = {
        "method": "Burst into actual local handler before worker consumption; independent sessions. "
                  "Synthetic 3ms render, 1ms pretend first-write and 3ms playback tail; not acoustic onset.",
        "count_per_session": count, "sessions_per_case": repetitions,
    }
    for enabled, distinct in ((False, False), (True, False), (False, True), (True, True)):
        rows, intake = [], []
        # Keep each source bounded and report the aggregate over fixed cases.
        for _ in range(repetitions):
            trial, times = await run(count, enabled, distinct)
            rows.extend(trial)
            intake.extend(times)
        summary = summarize(rows, "warm")
        summary["intake_ms"] = percentiles(intake)
        results[f"{'on' if enabled else 'off'}_{'distinct' if distinct else 'repeated'}"] = summary
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--count", type=int, choices=range(2, 301), default=250, metavar="2..300")
    ap.add_argument("--sessions", type=int, choices=range(1, 6), default=4, metavar="1..5")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as root:
        apply_user_paths(UserDataPaths(Path(root), portable=True))
        print(json.dumps(asyncio.run(benchmark(args.count, args.sessions)), indent=2))


if __name__ == "__main__":
    main()
