"""InstanceManager never replaces an explicitly chosen instance."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# Loaded by path to avoid the circular import through tts/__init__.py.
import importlib.util

_spec = importlib.util.spec_from_file_location(
    "lindoma.tts.instance",
    str(Path(__file__).parent.parent / "src" / "lindoma" / "tts" / "instance.py"),
)
_instance_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_instance_mod)

InstanceManager = _instance_mod.InstanceManager

from lindoma.voices.model import VoiceSource


def test_manager_speak_specific_instance_not_found():
    """An explicit instance is never silently replaced."""
    manager = InstanceManager()
    with pytest.raises(ValueError, match="Unknown TTS instance"):
        asyncio.run(
            manager.speak("hello", "en-US-AriaNeural", VoiceSource.EDGE, instance_id="nonexistent")
        )
    assert not manager.instance_ids
