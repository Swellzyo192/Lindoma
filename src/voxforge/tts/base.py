"""
TTS Engine base class — all engines implement this interface.
"""

from __future__ import annotations

from pathlib import Path

from voxforge.tts._base_types import TTSEngine, BaseEngine
from voxforge.voices.model import Voice, VoicePreview
