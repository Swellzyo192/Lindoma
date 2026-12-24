"""Live end-to-end slice for step A1 device routing.

Real SimpleModeController + real Piper engine + real play_wav + real device
enumeration. The chat source is a one-shot listener that injects exactly one
message (the listener's only job is delivery), so the slice is deterministic
and needs no live Twitch connection. Everything downstream of the message is
real: synthesis, playback, and output-device routing.

Prints: the full output-device list, the selected NON-default device, the
device parameter that actually reaches the player, and the playback fact.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import datetime
from pathlib import Path

# Load .env so any credentials are present (not strictly needed for the slice).
env_path = Path(__file__).resolve().parent / ".env"
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

import sounddevice as sd

from lindoma.chat.listeners import BaseChatListener, ChatEventListener, ChatMessage
from lindoma.core import audio_devices
from lindoma.core.runtime import DEFAULT_VOICE, SimpleModeController, play_wav

CHANNEL = "lindoma_live_check"
PREFERRED = "Speakers (Realtek HDA Primary output)"


def _can_open(index: int) -> bool:
    """True when PortAudio can actually open ``index`` for playback."""
    try:
        with sd.OutputStream(device=index, channels=2, samplerate=22050):
            return True
    except Exception:
        return False


class OneShotListener(BaseChatListener):
    """Connects, injects one chat message, then idles until disconnected."""

    def __init__(self) -> None:
        self._event: ChatEventListener | None = None
        self._channel = ""
        self._stopped = asyncio.Event()
        self.injected = False

    def set_event_listener(self, listener: ChatEventListener) -> None:
        self._event = listener

    async def connect(self, channel: str) -> None:
        self._channel = channel
        if self._event is not None and self._event.on_message is not None and not self.injected:
            self.injected = True
            msg = ChatMessage(
                user="live_probe",
                message="Живая проверка маршрутизации звука на выбранное устройство.",
                timestamp=datetime.now(),
                platform="twitch",
                channel=channel,
            )
            # Fire synchronously; the controller handler marshals onto its loop.
            self._event.on_message(msg)

    async def disconnect(self) -> None:
        self._stopped.set()

    async def send_message(self, message: str) -> None:  # pragma: no cover
        pass

    async def wait_disconnected(self) -> None:
        await self._stopped.wait()


def main() -> int:
    print("=" * 70)
    print("LIVE SLICE — ШАГ A1 output-device routing")
    print("=" * 70)

    # 1. Real device list.
    devices = audio_devices.list_output_devices()
    print(f"\n[devices] {len(devices)} output devices:")
    for d in devices:
        mark = "  <== DEFAULT" if d.is_default else ""
        print(f"  idx={d.index:>3} ch={d.max_output_channels} {d.name!r}{mark}")

    # 2. Pick a NON-default device that PortAudio can actually open.
    #    The same physical device is enumerated under several host APIs, so we
    #    dedupe by the index the worker would resolve the name to, and keep the
    #    first one that opens. This is the real, working non-default output.
    non_default = [d for d in devices if not d.is_default]
    chosen = None
    resolved_index = None
    seen: set[int] = set()
    # Prefer the configured device name if it is openable, else first openable.
    ordered = sorted(non_default, key=lambda d: 0 if d.name == PREFERRED else 1)
    for d in ordered:
        idx = audio_devices.resolve_device_index(d.name, devices)
        if idx is None or idx in seen:
            continue
        seen.add(idx)
        if _can_open(idx):
            chosen = d
            resolved_index = idx
            break
    if chosen is None and non_default:
        chosen = non_default[0]
        resolved_index = audio_devices.resolve_device_index(chosen.name, devices)
    if chosen is None:
        print("\n[result] no non-default device available; using system default")
        selected = None
    else:
        selected = chosen.name
        print(
            f"\n[selected] NON-default device: idx={resolved_index} name={selected!r} "
            f"(openable={_can_open(resolved_index) if resolved_index is not None else False})"
        )

    # 3. Recording player wrapper around the REAL play_wav.
    played: list[dict] = []

    def player(wav: bytes, volume: float, device) -> None:
        rec = {
            "device": device,
            "volume": volume,
            "bytes": len(wav),
            "t": time.perf_counter(),
            "done": False,
        }
        played.append(rec)
        print(f"\n[player] sd.play(device={device!r}, volume={volume}, bytes={len(wav)})")
        play_wav(wav, volume=volume, device=device)
        rec["done"] = True
        print(f"[player] playback finished on device={device!r}")

    statuses: list[tuple[str, str]] = []

    def on_status(text: str, kind: str) -> None:
        statuses.append((text, kind))
        print(f"[status:{kind}] {text}")

    controller = SimpleModeController(
        engines=None,  # real default engines (piper local)
        listener_factory=lambda: OneShotListener(),
        player=player,
        list_devices=audio_devices.list_output_devices,
        on_status=on_status,
        max_messages=1,
        reconnect_delay=0.2,
        join_timeout=20.0,
    )

    print(f"\n[start] channel=#{CHANNEL} voice={DEFAULT_VOICE} device={selected!r}")
    controller.start(CHANNEL, DEFAULT_VOICE, device=selected)

    # 4. Wait for playback to actually COMPLETE (max_messages=1 self-stops after).
    deadline = time.time() + 40.0
    while time.time() < deadline:
        if played and played[0]["done"]:
            break
        if controller.played >= 1:
            break
        if not controller.running and played:
            break
        time.sleep(0.1)

    # Cleanup (worker already self-stops after max_messages=1).
    controller.stop()

    print("\n" + "=" * 70)
    print("RESULT")
    print("=" * 70)
    print(f"selected device      : {selected!r}")
    print(f"resolved index       : {resolved_index!r}")
    if played:
        rec = played[0]
        print(f"device in sd.play    : {rec['device']!r}")
        print(f"playback bytes       : {rec['bytes']}")
        print(f"playback completed   : {rec['done']}")
        print(f"played count         : {controller.played}")
        # The worker resolves the selected name to a concrete device index, so
        # sd.play receives that index — verify it matches the chosen device.
        matches = rec["device"] == resolved_index if selected else rec["device"] is None
        ok = rec["done"] and matches
        print(f"device matches choice: {matches}")
    else:
        print("playback             : NONE (no message processed)")
        ok = False
    print(f"controller.error     : {controller.error!r}")
    print("=" * 70)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
