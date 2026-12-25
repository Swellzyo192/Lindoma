"""TTS engine protocol and base class — no external dependencies."""

from __future__ import annotations

import io
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from lindoma.voices.model import VoicePreview

if TYPE_CHECKING:
    from lindoma.voices.model import Voice


@runtime_checkable
class TTSEngine(Protocol):
    """Protocol for all TTS engine adapters."""

    @property
    def id(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def is_cloud(self) -> bool: ...
    @property
    def cpu_impact(self) -> str: ...
    @property
    def ram_impact_mb(self) -> int: ...

    def list_voices(self) -> list[Voice]: ...
    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes: ...
    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path: ...
    def preview(self, voice_id: str, sample_text: str) -> object: ...


class BaseEngine(ABC):
    """Abstract base for TTS engine adapters."""

    @property
    @abstractmethod
    def id(self) -> str: ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def is_cloud(self) -> bool: ...

    @property
    def cpu_impact(self) -> str:
        return "none" if self.is_cloud else "medium"

    @property
    def ram_impact_mb(self) -> int:
        return 10 if self.is_cloud else 100

    @abstractmethod
    def list_voices(self) -> list[Voice]: ...

    @abstractmethod
    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech and return WAV bytes."""
        ...

    def generate_file(
        self, text: str, voice_id: str, output_path: Path | str, speed: float = 1.0
    ) -> Path:
        """Generate speech to a WAV file."""
        audio = self.speak(text, voice_id, speed)
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(audio)
        return path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a short preview."""
        audio = self.speak(sample_text[:30], voice_id)
        with wave.open(io.BytesIO(audio)) as wav:
            duration_ms = int(wav.getnframes() * 1000 / wav.getframerate())
        return VoicePreview(voice_id, audio, duration_ms, self.id)
