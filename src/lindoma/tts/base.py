"""
TTS Engine base class — all engines implement this interface.
"""

from __future__ import annotations

from pathlib import Path

from lindoma.tts._base_types import TTSEngine, BaseEngine
from lindoma.voices.model import Voice, VoicePreview
