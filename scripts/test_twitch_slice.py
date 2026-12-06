"""Twitch -> Piper -> audio vertical slice (step 3).

Pipeline: chat message -> clamp to 200 chars -> FIFO queue -> sequential
worker (Piper voice loaded exactly ONCE, then synth -> play, strictly one
message at a time). Basic auto-reconnect on permanent websocket close.

Credentials are read from .env / environment, NEVER hardcoded (see README):
    VOXFORGE_TWITCH_CLIENT_ID — Twitch application Client ID
    VOXFORGE_TWITCH_TOKEN     — user access token, scope user:read:chat

Usage:
    python scripts/test_twitch_slice.py --channel <name> [--voice ID] [--max N]

Exit codes: 0 — success; 1 — credentials/channel error; 2 — no audio device.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import signal
import sys
import time

from voxforge.chat.listeners import (
    ChatEventListener,
    ChatMessage,
    TwitchListener,
    clamp_text,
)
from voxforge.core.env import load_env_file
from voxforge.tts.piper_engine import PiperEngine

DEFAULT_VOICE = "ru_RU-irina-medium"
MAX_TEXT = 200
QUEUE_SIZE = 100
REQUIRED_ENV = ("VOXFORGE_TWITCH_CLIENT_ID", "VOXFORGE_TWITCH_TOKEN")


def log(tag: str, text: str) -> None:
    print(f"[{tag}] {text}", flush=True)


def play_wav(wav_bytes: bytes) -> None:
    """Decode WAV bytes and play them on the default output device (blocking)."""
    import sounddevice as sd
    import soundfile as sf

    data, sample_rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    sd.play(data, sample_rate)
    sd.wait()


def make_chat_handler(loop_queue: asyncio.Queue):
    """ChatMessage -> clamp -> FIFO queue (drop-oldest on overflow)."""

    def handler(msg: ChatMessage) -> None:
        text = clamp_text(msg.message, MAX_TEXT)
        if not text:
            return
        if loop_queue.full():
            try:
                loop_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        loop_queue.put_nowait((msg.user, text))

    return handler


async def worker(engine, loop_queue, voice_id, max_messages, stop) -> int:
    """Sequential worker: ensure_voice ONCE, then synth+play one by one."""
    t0 = time.perf_counter()
    await asyncio.to_thread(engine.ensure_voice, voice_id)
    log("piper", f"voice ready: {voice_id} ({time.perf_counter() - t0:.1f}s)")

    played = 0
    while not stop.is_set():
        if max_messages and played >= max_messages:
            break
        item = await loop_queue.get()
        if item is None:  # shutdown sentinel
            break
        user, text = item
        log("chat", f"{user}: {text}")

        t0 = time.perf_counter()
        wav = await asyncio.to_thread(engine.speak, text, voice_id)
        log("piper", f"synth {time.perf_counter() - t0:.1f}s ({len(wav)} bytes)")

        try:
            await asyncio.to_thread(play_wav, wav)
        except Exception as exc:  # noqa: BLE001
            log("audio", f"playback failed: {exc}")
            raise SystemExit(2) from exc
        log("audio", "play")
        played += 1
    return played


async def supervise(listener, channel, stop) -> None:
    """Connect and keep the subscription alive; basic auto-reconnect."""
    attempt = 0
    while not stop.is_set():
        try:
            await listener.connect(channel)
        except RuntimeError:  # credentials / bad channel — fatal
            raise
        except Exception as exc:  # noqa: BLE001 — network/HTTP drop
            attempt += 1
            delay = min(2**attempt, 30)
            log("twitch", f"connect failed: {exc} — retry in {delay}s")
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                continue
            break

        log("twitch", f"connected: #{channel} (EventSub websocket)")
        attempt = 0

        # twitchio handles transient drops (session_reconnect) internally;
        # websocket_closed means the session is gone for good -> reconnect.
        disconnected = asyncio.ensure_future(listener.wait_disconnected())
        stopped = asyncio.ensure_future(stop.wait())
        await asyncio.wait(
            {disconnected, stopped}, return_when=asyncio.FIRST_COMPLETED
        )
        disconnected.cancel()
        stopped.cancel()
        if stop.is_set():
            break
        log("twitch", "connection lost — reconnecting...")
        await asyncio.sleep(2)


async def run(args) -> int:
    load_env_file()
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name, "").strip()]
    if missing:
        log("error", "missing credentials: " + ", ".join(missing))
        log("error", "fill them in .env — see README (Twitch credentials)")
        return 1

    try:
        import sounddevice as sd

        devices = sd.query_devices()
    except Exception as exc:  # noqa: BLE001 — PortAudio missing / no device
        log("error", f"audio unavailable: {exc}")
        return 2
    if not devices:
        log("error", "no audio devices found")
        return 2

    loop_queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
    engine = PiperEngine()
    listener = TwitchListener()
    listener.set_event_listener(
        ChatEventListener(on_message=make_chat_handler(loop_queue))
    )
    stop = asyncio.Event()

    def request_stop() -> None:
        if not stop.is_set():
            stop.set()
            loop_queue.put_nowait(None)

    loop = asyncio.get_running_loop()
    installed = False
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
            installed = True
        except (NotImplementedError, RuntimeError, ValueError):
            pass
    if not installed:
        signal.signal(signal.SIGINT, lambda *_: request_stop())

    log("start", f"channel=#{args.channel} voice={args.voice} "
                  f"max_messages={args.max or 'inf'}")
    worker_task = asyncio.create_task(
        worker(engine, loop_queue, args.voice, args.max, stop)
    )
    supervise_task = asyncio.create_task(supervise(listener, args.channel, stop))

    played = 0
    try:
        done, _pending = await asyncio.wait(
            {worker_task, supervise_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            exc = task.exception()
            if exc is not None:
                raise exc
        if worker_task in done:
            played = worker_task.result()
    finally:
        request_stop()
        for task in (worker_task, supervise_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(worker_task, supervise_task, return_exceptions=True)
        await listener.disconnect()

    log("done", f"spoken messages: {played}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Twitch -> Piper -> audio vertical slice (step 3)"
    )
    parser.add_argument("--channel", required=True, help="Twitch channel name")
    parser.add_argument(
        "--voice", default=DEFAULT_VOICE, help="Piper voice id (default: irina)"
    )
    parser.add_argument(
        "--max", type=int, default=0, help="stop after N messages (0 = unlimited)"
    )
    args = parser.parse_args()
    args.channel = args.channel.lstrip("#").strip()
    if not args.channel:
        log("error", "empty --channel")
        return 1
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        log("stop", "interrupted by user")
        return 0
    except RuntimeError as exc:
        log("fatal", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())