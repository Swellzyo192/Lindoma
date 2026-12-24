"""Shared types for Lindoma TTS module."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from lindoma.voices.model import VoiceSource


# ============================================
# Instance priorities
# ============================================


class InstancePriority(Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


_PRIORITY_ORDER = {InstancePriority.HIGH: 3, InstancePriority.NORMAL: 2, InstancePriority.LOW: 1}


# ============================================
# Audio routing
# ============================================


@dataclass(frozen=True)
class AudioRoute:
    """A pending audio speak request in the routing queue."""

    text: str
    voice_id: str
    source: VoiceSource
    volume: float = 1.0
    speed: float = 1.0
    priority: InstancePriority = InstancePriority.NORMAL
    instance_id: Optional[str] = None


@dataclass
class AudioMixResult:
    """Result of mixing multiple audio streams."""

    mixed_audio: bytes
    active_count: int
    failed: list[str]


# ============================================
# State
# ============================================


class InstanceState(Enum):
    IDLE = "idle"
    SPEAKING = "speaking"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"
    SHUTDOWN = "shutdown"
