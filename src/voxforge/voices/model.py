"""
Voice model — unified representation across all TTS engines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from enum import Enum
from typing import Optional


class VoiceSource(str, Enum):
    PIPER = "piper"
    KOKORO = "kokoro"
    EDGE = "edge"
    AZURE = "azure"
    ELEVENLABS = "elevenlabs"
    SYSTEM = "system"


class VoiceQuality(str, Enum):
    X_LOW = "x_low"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    NEURAL = "neural"  # for cloud engines


class VoiceGender(str, Enum):
    MALE = "male"
    FEMALE = "female"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class Voice:
    """Unified voice model — works across all TTS engines."""

    # Identity
    id: str                           # unique identifier (engine-specific)
    name: str                         # display name
    source: VoiceSource               # which engine provides this voice
    language: str                     # ISO 639-1 (en, ru, fr...)
    language_name: str                # "English", "Русский"...
    quality: VoiceQuality             # quality tier
    gender: VoiceGender               # voice gender
    accent: Optional[str] = None      # regional accent (us, gb, ru...)

    # Location
    is_local: bool = False            # model downloaded locally
    download_size_mb: float = 0.0     # MB (0 for cloud voices)

    # Metadata
    rating: float = 0.0               # user rating 0.0-5.0
    usage_count: int = 0              # times played
    tags: list[str] = field(default_factory=list)  # ["calm", "fast", "whisper"...]
    preview_path: Optional[Path] = None  # cached 3-sec preview WAV

    # Computed
    @property
    def popularity(self) -> float:
        """Popularity score = 60% rating + 40% usage (normalized)."""
        rating_norm = min(self.rating / 5.0, 1.0)
        usage_norm = min(self.usage_count / 100.0, 1.0)
        return 0.6 * rating_norm + 0.4 * usage_norm

    @property
    def is_cloud(self) -> bool:
        return not self.is_local

    def __post_init__(self):
        # Normalize language to lowercase
        if self.language:
            object.__setattr__(self, 'language', self.language.lower())


@dataclass
class VoiceFilter:
    """Filter for voice discovery."""
    language: Optional[str] = None           # ISO 639-1
    source: Optional[VoiceSource] = None
    quality: Optional[VoiceQuality] = None
    gender: Optional[VoiceGender] = None
    query: Optional[str] = None              # full-text search
    sort: str = "popularity"                 # "popularity" | "rating" | "name" | "downloads"
    show_local_only: bool = False            # filter to local voices only


@dataclass
class VoicePreview:
    """Result of a voice preview request."""
    voice_id: str
    audio_data: bytes                       # WAV bytes
    duration_ms: int
    engine: str
