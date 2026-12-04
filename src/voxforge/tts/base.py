"""
TTS Engine base class — all engines implement this interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Protocol, runtime_checkable

from voxforge.voices.model import Voice, VoicePreview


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
    def cpu_impact(self) -> str: ...  # "none" | "low" | "medium" | "high"
    @property
    def ram_impact_mb(self) -> int: ...

    def list_voices(self) -> list[Voice]: ...
    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes: ...
    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path: ...
    def preview(self, voice_id: str, sample_text: str) -> VoicePreview: ...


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

    @abstractmethod
    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path:
        """Generate speech to a file."""
        ...

    @abstractmethod
    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a 3-second preview for the voice picker."""
        ...
