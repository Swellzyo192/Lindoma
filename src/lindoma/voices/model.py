"""Voice model — unified representation across all TTS engines."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class VoiceSource(str, Enum):
    PIPER = "piper"
    KOKORO = "kokoro"
    KOKORO_RU = "kokoro_ru"
    SILERO = "silero"
    SILERO_CIS = "silero_cis"
    EDGE = "edge"
    AZURE = "azure"
    ELEVENLABS = "elevenlabs"
    SYSTEM = "system"

    @classmethod
    def from_string(cls, value: str) -> VoiceSource:
        try:
            return cls(value.lower())
        except ValueError:
            valid = ", ".join(m.value for m in cls)
            raise ValueError(f"Unknown VoiceSource: {value!r}. Valid: {valid}") from None

    def __str__(self) -> str:
        return self.value


class VoiceQuality(str, Enum):
    X_LOW = "x_low"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    STANDARD = "standard"
    NEURAL = "neural"  # for cloud engines

    @classmethod
    def from_string(cls, value: str) -> VoiceQuality:
        try:
            return cls(value.lower())
        except ValueError:
            valid = ", ".join(m.value for m in cls)
            raise ValueError(f"Unknown VoiceQuality: {value!r}. Valid: {valid}") from None

    def __str__(self) -> str:
        return self.value


class VoiceGender(str, Enum):
    MALE = "male"
    FEMALE = "female"
    NEUTRAL = "neutral"

    @classmethod
    def from_string(cls, value: str) -> VoiceGender:
        try:
            return cls(value.lower())
        except ValueError:
            valid = ", ".join(m.value for m in cls)
            raise ValueError(f"Unknown VoiceGender: {value!r}. Valid: {valid}") from None

    def __str__(self) -> str:
        return self.value


# Languages of the main audience, shown before the others.
FIRST_LANGUAGES = ("ru", "en")


def language_rank(code: str) -> int:
    """Sort key that puts the first languages before all the others."""
    return FIRST_LANGUAGES.index(code) if code in FIRST_LANGUAGES else len(FIRST_LANGUAGES)


def recommended_order(voice: Voice) -> tuple[int, str, str]:
    """Sort key: first languages, then the rest by code; by name inside a language."""
    return language_rank(voice.language), voice.language, voice.name.lower()


@dataclass(frozen=True)
class Voice:
    """Unified voice model — works across all TTS engines."""

    # Identity
    id: str  # unique identifier (engine-specific)
    name: str  # display name
    source: VoiceSource  # which engine provides this voice
    language: str  # ISO 639-1 (en, ru, fr...)
    language_name: str  # "English", "Russian"...
    quality: VoiceQuality  # quality tier
    gender: VoiceGender | None = None
    accent: str | None = None  # regional accent (us, gb, ru...)

    # Location
    is_local: bool = False  # model downloaded locally
    download_size_mb: float = 0.0  # MB (0 for cloud voices)

    # Metadata
    popularity: float = 0.0  # popularity score (computed or explicit)
    rating: float = 0.0  # user rating 0.0-5.0
    usage_count: int = 0  # times played
    tags: tuple[str, ...] = field(default_factory=tuple)
    preview_path: Path | None = None  # cached 3-sec preview WAV

    # Computed
    @property
    def is_cloud(self) -> bool:
        if self.source in (VoiceSource.SILERO, VoiceSource.SILERO_CIS, VoiceSource.KOKORO_RU):
            return False  # an uninstalled local-only pack is not a cloud engine
        return not self.is_local

    def __post_init__(self):
        # Normalize language to lowercase
        if self.language:
            object.__setattr__(self, "language", self.language.lower())

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Voice):
            return NotImplemented
        return self.id < other.id


@dataclass
class VoiceFilter:
    """Filter for voice discovery."""

    language: str | None = None  # ISO 639-1
    source: VoiceSource | None = None
    quality: VoiceQuality | None = None
    gender: VoiceGender | None = None
    query: str | None = None  # full-text search
    sort: str = "recommended"  # "recommended" | "rating" | "name" | "downloads"
    show_local_only: bool = False  # filter to local voices only


@dataclass
class VoicePreview:
    """Result of a voice preview request."""

    voice_id: str
    audio_data: bytes  # WAV bytes
    duration_ms: int
    engine: str
