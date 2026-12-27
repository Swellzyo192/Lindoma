"""Offline scheduling experiment; in-memory audio sink and simulated work, not engine or hardware performance."""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lindoma.chat.listeners import ChatMessage
from lindoma.core.logger import EventLogger
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import StreamOptions
from lindoma.user_paths import UserDataPaths, apply_user_paths
from profile_stream_latency import EVENTS, STREAM, percentiles, summarize


class SyntheticEngine:
    def __init__(self, cold: bool) -> None:
        self.cold = cold
        self.preparation_ms = 0.0

    def ensure_voice(self, voice: str) -> None:
        start = time.perf_counter()
        if self.cold:
            time.sleep(.012)
            self.cold = False
        self.preparation_ms = (time.perf_counter() - start) * 1000

    def speak(self, text: str, voice: str, /, speed: float = 1.0) -> bytes:
        time.sleep(.003)
        return b"block"


class Metrics(EventLogger):
    def __init__(self) -> None:
        super().__init__("synthetic_benchmark")
        self.rows: list[dict[str, object]] = []

    def log(self, event: str, level: str = "info", **fields: object) -> None:
        if event in EVENTS:
            self.rows.append({"event": event, **{k: fields[k] for k in (*STREAM, "duration_ms", "reason") if k in fields}})


async def trial(count: int, cold: bool, interval: float) -> tuple[list[dict[str, object]], float, list[float]]:
    engine = SyntheticEngine(cold)
    logger = Metrics()

    def play(block: bytes, volume: float) -> None:
        time.sleep(.001)
        with io.BytesIO() as sink:
            if sink.write(block) != len(block):
                raise RuntimeError("short write to synthetic sink")
            controller._first_block()
        time.sleep(.003)

    controller = SimpleModeController(engines={"piper": engine}, player=play,
                                      filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0))
    controller._log = logger
    controller.options = StreamOptions(depth=1)
    queue: asyncio.Queue[tuple[str, str, str, float] | None] = asyncio.Queue(maxsize=count + 1)
    deliver = controller._make_handler(queue)
    worker = asyncio.create_task(controller._worker(queue, controller._voice_id, asyncio.Event()))
    msg = ChatMessage("fixture", "Тест", datetime(2000, 1, 1, tzinfo=timezone.utc), "twitch")
    intake = []
    for i in range(count):
        if i and interval:
            await asyncio.sleep(interval)
        start = time.perf_counter()
        deliver(msg)
        intake.append((time.perf_counter() - start) * 1000)
    queue.put_nowait(None)
    if await worker != count:
        raise RuntimeError("synthetic messages did not all complete")
    return logger.rows, engine.preparation_ms, intake


async def benchmark(runs: int, messages: int) -> dict[str, object]:
    result: dict[str, object] = {"method": "Synthetic 12ms cold setup; 3ms synth, 1ms sink write, 3ms playback tail. "
                                "Depth 1. No model, device, network, acoustic measurement or platform timestamps."}
    for name, count, cold, interval in (("cold_first", 1, True, 0.), ("warm_spaced", messages, False, .02),
                                        ("warm_burst", messages, False, 0.)):
        rows, preps, intakes = [], [], []
        for _ in range(runs):
            trial_rows, prep, intake = await trial(count, cold, interval)
            rows.extend(trial_rows)
            preps.append(prep)
            intakes.extend(intake)
        summary = summarize(rows, "cold" if cold else "warm")
        summary["simulated_prepare_ms"] = percentiles(preps)
        summary["local_intake_handler_ms"] = percentiles(intakes)
        result[name] = summary
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", type=int, choices=range(1, 11), default=5, metavar="1..10")
    ap.add_argument("--messages", type=int, choices=range(2, 51), default=20, metavar="2..50")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        apply_user_paths(UserDataPaths(Path(scratch), portable=True))
        print(json.dumps(asyncio.run(benchmark(args.runs, args.messages)), indent=2))


if __name__ == "__main__":
    main()
