"""
TTS Engine base class — all engines implement this interface.
"""

from __future__ import annotations

from pathlib import Path as Path

from lindoma.tts._base_types import TTSEngine as TTSEngine, BaseEngine as BaseEngine
from lindoma.voices.model import Voice as Voice, VoicePreview as VoicePreview
