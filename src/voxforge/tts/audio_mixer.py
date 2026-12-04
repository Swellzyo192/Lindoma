"""AudioMixer — concurrent PCM mixing with ducking support."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, Optional

from voxforge.tts.audio_utils import apply_volume as _apply_volume, mix_pcm_streams as _mix_pcm_streams
from voxforge.tts.types import AudioMixResult


class DuckMode(Enum):
    """How to handle overlapping speech."""
    MIX = "mix"        # Sum all streams
    DUCK = "duck"      # Lower non-high priority by 70%
    PREEMPT = "preempt" # Stop lower priority, play high priority


@dataclass
class MixSlot:
    """A single audio stream being mixed."""
    instance_id: str
    audio: bytes
    volume: float
    priority: str  # "high", "normal", "low"
    started_at: float  # monotonic time
    finished: bool = False


@dataclass
class MixRequest:
    """A speak request that produces an audio mix."""
    instance_id: str
    text: str
    voice_id: str
    source: str
    volume: float = 1.0
    speed: float = 1.0
    priority: str = "normal"


class AudioMixer:
    """Mixes concurrent PCM audio streams with ducking."""

    def __init__(self, duck_mode: DuckMode = DuckMode.MIX, duck_factor: float = 0.3):
        self.duck_mode = duck_mode
        self.duck_factor = duck_factor
        self._slots: list[MixSlot] = []
        self._lock = threading.Lock()

    @property
    def active_count(self) -> int:
        return sum(1 for s in self._slots if not s.finished)

    def add_slot(self, slot: MixSlot) -> None:
        with self._lock:
            self._slots.append(slot)

    def remove_slot(self, instance_id: str) -> bool:
        with self._lock:
            for i, s in enumerate(self._slots):
                if s.instance_id == instance_id:
                    self._slots.pop(i)
                    return True
        return False

    def get_slots(self) -> list[MixSlot]:
        with self._lock:
            return list(self._slots)

    def mix(self) -> AudioMixResult:
        """Mix all active slots. Returns AudioMixResult."""
        with self._lock:
            active = [s for s in self._slots if not s.finished]

        if not active:
            return AudioMixResult(mixed_audio=b"", active_count=0, failed=[])

        # Apply ducking if needed
        has_high = any(s.priority == "high" for s in active)

        audio_streams = []
        for slot in active:
            vol = slot.volume
            if has_high and slot.priority != "high" and self.duck_mode == DuckMode.DUCK:
                vol *= self.duck_factor
            audio_streams.append((slot.audio, vol))

        mixed = _mix_pcm_streams(audio_streams) if audio_streams else b""

        failed = [s.instance_id for s in active if len(s.audio) == 0]
        return AudioMixResult(
            mixed_audio=mixed,
            active_count=len(active),
            failed=failed,
        )

    def clear(self) -> None:
        with self._lock:
            self._slots.clear()
