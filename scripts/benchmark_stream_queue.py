"""Offline scheduler trial. No network, model, sound device, or acoustic measurements."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from profile_stream_latency import percentiles

from lindoma.chat.listeners import ChatMessage
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.user_paths import UserDataPaths, apply_user_paths

if TYPE_CHECKING:
    from profile_stream_latency import Quantiles

    from lindoma.chat.listeners import ChatEventListener


@dataclass
class Fixture:
    count: int
    spacing_s: float
    load_s: float
    arrivals: list[float] = field(default_factory=list)
    first_sink_ms: list[float] = field(default_factory=list)
    submitted: threading.Event = field(default_factory=threading.Event)
    ready: threading.Event = field(default_factory=threading.Event)
    listener: ChatEventListener | None = None

    def set_event_listener(self, listener: ChatEventListener) -> None:
        self.listener = listener

    async def connect(self, _channel: str) -> None:
        if self.listener is None or self.listener.on_message is None:
            message = "missing intake handler"
            raise RuntimeError(message)
        if not self.load_s and not await asyncio.to_thread(self.ready.wait, 5):
            message = "synthetic engine did not warm up"
            raise RuntimeError(message)
        for index in range(self.count):
            if index and self.spacing_s:
                await asyncio.sleep(self.spacing_s)
            msg = ChatMessage(
                "fixture", f"fixture {index}", datetime(2000, 1, 1, tzinfo=UTC), "twitch"
            )
            self.arrivals.append(time.perf_counter())
            self.listener.on_message(msg)
            self.submitted.set()

    @staticmethod
    async def wait_disconnected() -> bool:
        return True

    @staticmethod
    async def disconnect() -> None:
        return

    def ensure_voice(self, _voice: str) -> None:
        if self.load_s:
            if not self.submitted.wait(5):
                message = "missing first synthetic arrival"
                raise RuntimeError(message)
            time.sleep(self.load_s)
        self.ready.set()

    @staticmethod
    def speak(text: str, _voice: str) -> bytes:
        time.sleep(0.003)
        return text.removeprefix("fixture ").encode("ascii")

    def sink(self, data: bytes, _volume: float) -> None:
        index = int(data)
        if index != len(self.first_sink_ms):
            message = "synthetic FIFO mismatch"
            raise RuntimeError(message)
        self.first_sink_ms.append(1000 * (time.perf_counter() - self.arrivals[index]))
        time.sleep(0.004)


def trial(fixture: Fixture) -> list[float]:
    controller = SimpleModeController(
        engines={"piper": fixture},
        listener_factory=lambda: fixture,
        player=fixture.sink,
        list_devices=list,
        filter_settings=FilterSettings(
            cooldown_seconds=0,
            max_message_age_s=0,
        ),
    )
    controller.start("fixture")
    try:
        failure = controller.wait(10)
        if (
            failure
            or controller.running
            or controller.played != fixture.count
            or controller.drop_counts
        ):
            message = "synthetic session did not finish in FIFO order"
            raise RuntimeError(message) from failure
    finally:
        if controller.running:
            controller.stop()
    return fixture.first_sink_ms


def benchmark(runs: int, messages: int) -> dict[str, Quantiles]:
    scenarios = (
        ("cold_first", 1, 0.0, 0.012),
        ("warm_spaced", messages, 0.020, 0.0),
        ("warm_burst", messages, 0.0, 0.0),
    )
    return {
        name: percentiles(
            [latency for _ in range(runs) for latency in trial(Fixture(count, spacing_s, load_s))]
        )
        for name, count, spacing_s, load_s in scenarios
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, choices=range(1, 11), default=5, metavar="1..10")
    parser.add_argument("--messages", type=int, choices=range(2, 51), default=20, metavar="2..50")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        apply_user_paths(UserDataPaths(Path(scratch), portable=True))
        try:
            result = benchmark(args.runs, args.messages)
        finally:
            # Windows cannot remove the temporary log while its file handler is open.
            logging.shutdown()
    print(json.dumps({"synthetic_intake_to_memory_sink_ms": result}, indent=2))


if __name__ == "__main__":
    main()
