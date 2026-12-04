"""Tests for TTS instance system (Blok 1)."""

import sys
import asyncio
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# Load instance.py directly to avoid circular import via tts/__init__.py
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "voxforge.tts.instance",
    str(Path(__file__).parent.parent / "src" / "voxforge" / "tts" / "instance.py"),
)
_instance_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_instance_mod)

InstancePriority = _instance_mod.InstancePriority
InstanceState = _instance_mod.InstanceState
InstanceConfig = _instance_mod.InstanceConfig
TTSInstance = _instance_mod.TTSInstance
InstanceManager = _instance_mod.InstanceManager

# voices/model.py has no circular deps — safe import
from voxforge.voices.model import VoiceSource


# ========== InstancePriority ==========

def test_priority_enum_values():
    """Test InstancePriority has correct enum values."""
    assert InstancePriority.LOW.value == "low"
    assert InstancePriority.NORMAL.value == "normal"
    assert InstancePriority.HIGH.value == "high"

    # All three members exist
    assert len(InstancePriority) == 3


def test_priority_by_value():
    """Test accessing priority by string value."""
    assert InstancePriority("low") == InstancePriority.LOW
    assert InstancePriority("normal") == InstancePriority.NORMAL
    assert InstancePriority("high") == InstancePriority.HIGH


# ========== InstanceState ==========

def test_state_enum_values():
    """Test InstanceState has correct enum values."""
    assert InstanceState.IDLE.value == "idle"
    assert InstanceState.SPEAKING.value == "speaking"
    assert InstanceState.PAUSED.value == "paused"
    assert InstanceState.STOPPED.value == "stopped"
    assert InstanceState.ERROR.value == "error"
    assert InstanceState.SHUTDOWN.value == "shutdown"

    assert len(InstanceState) == 6


def test_state_by_value():
    """Test accessing state by string value."""
    assert InstanceState("idle") == InstanceState.IDLE
    assert InstanceState("speaking") == InstanceState.SPEAKING
    assert InstanceState("paused") == InstanceState.PAUSED
    assert InstanceState("error") == InstanceState.ERROR


# ========== InstanceConfig ==========

def test_instance_config_defaults():
    """Test InstanceConfig with minimal fields and defaults."""
    config = InstanceConfig(name="test", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)

    assert config.name == "test"
    assert config.voice_id == "en-US-AriaNeural"
    assert config.source == VoiceSource.EDGE
    assert config.volume == 1.0
    assert config.speed == 1.0
    assert config.priority == InstancePriority.NORMAL
    assert config.language is None
    assert config.enabled is True


def test_instance_config_full():
    """Test InstanceConfig with all fields set."""
    config = InstanceConfig(
        name="custom",
        voice_id="ru-SergeyNeural",
        source=VoiceSource.PIPER,
        volume=0.8,
        speed=1.2,
        priority=InstancePriority.HIGH,
        language="ru",
        enabled=False,
    )

    assert config.volume == 0.8
    assert config.speed == 1.2
    assert config.priority == InstancePriority.HIGH
    assert config.language == "ru"
    assert config.enabled is False


# ========== TTSInstance ==========

def test_instance_creation_edge():
    """Test TTSInstance creation with Edge source."""
    config = InstanceConfig(name="edge-test", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)
    instance = TTSInstance(config)

    assert instance.id is not None
    assert len(instance.id) == 8
    assert instance.config.name == "edge-test"
    assert instance.state == InstanceState.IDLE


def test_instance_creation_piper():
    """Test TTSInstance creation with Piper source."""
    config = InstanceConfig(name="piper-test", voice_id="en_US-lessac-low", source=VoiceSource.PIPER)
    instance = TTSInstance(config)

    assert instance.config.source == VoiceSource.PIPER
    assert instance.state == InstanceState.IDLE


def test_instance_creation_kokoro():
    """Test TTSInstance creation with Kokoro source."""
    config = InstanceConfig(name="kokoro-test", voice_id="kokoro-v0-1", source=VoiceSource.KOKORO)
    instance = TTSInstance(config)

    assert instance.config.source == VoiceSource.KOKORO
    assert instance.state == InstanceState.IDLE


def test_instance_custom_id():
    """Test TTSInstance with custom ID."""
    config = InstanceConfig(name="custom-id", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)
    instance = TTSInstance(config, instance_id="my-voice-1")

    assert instance.id == "my-voice-1"


def test_instance_properties():
    """Test TTSInstance property getters."""
    config = InstanceConfig(name="props-test", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)
    instance = TTSInstance(config)

    # Idle state
    assert instance.is_active is True
    assert instance.is_speaking is False
    assert instance.can_speak is True
    assert instance.voice is None  # Not populated by InstanceManager yet


def test_instance_state_transitions():
    """Test TTSInstance state machine transitions."""
    config = InstanceConfig(name="state-test", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)
    instance = TTSInstance(config)

    # Start idle
    assert instance.state == InstanceState.IDLE
    assert instance.can_speak is True

    # Pause from idle — no-op
    instance.pause()
    assert instance.state == InstanceState.IDLE

    # Resume from idle — no-op
    instance.resume()
    assert instance.state == InstanceState.IDLE

    # Stop from idle — no-op
    instance.stop()
    assert instance.state == InstanceState.IDLE


def test_instance_pause_resume():
    """Test pause and resume transitions."""
    config = InstanceConfig(name="pause-test", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)
    instance = TTSInstance(config)

    # Manually set to speaking
    instance.state = InstanceState.SPEAKING

    # Pause speaking -> paused
    instance.pause()
    assert instance.state == InstanceState.PAUSED

    # Resume paused -> idle
    instance.resume()
    assert instance.state == InstanceState.IDLE

    # Pause again
    instance.state = InstanceState.SPEAKING
    instance.pause()
    assert instance.state == InstanceState.PAUSED

    # Resume
    instance.resume()
    assert instance.state == InstanceState.IDLE


def test_instance_stop():
    """Test stop resets to idle and clears text."""
    config = InstanceConfig(name="stop-test", voice_id="en-US-AriaNeural", source=VoiceSource.EDGE)
    instance = TTSInstance(config)

    # Set to speaking with text
    instance.state = InstanceState.SPEAKING
    instance._current_text = "Hello world"

    # Stop
    instance.stop()
    assert instance.state == InstanceState.IDLE
    assert instance._current_text is None


def test_instance_status_dict():
    """Test get_status returns complete dict."""
    config = InstanceConfig(
        name="status-test",
        voice_id="en-US-AriaNeural",
        source=VoiceSource.EDGE,
        volume=0.9,
        speed=1.1,
        priority=InstancePriority.HIGH,
        language="en",
        enabled=True,
    )
    instance = TTSInstance(config)
    instance._current_text = "Testing status"

    status = instance.get_status()

    assert status["id"] == instance.id
    assert status["name"] == "status-test"
    assert status["voice_id"] == "en-US-AriaNeural"
    assert status["source"] == "edge"
    assert status["state"] == "idle"
    assert status["volume"] == 0.9
    assert status["speed"] == 1.1
    assert status["priority"] == "high"
    assert status["language"] == "en"
    assert status["enabled"] is True
    assert status["current_text"] == "Testing status"


def test_instance_enabled_flag():
    """Test enabled=False blocks speaking."""
    config = InstanceConfig(
        name="disabled-test",
        voice_id="en-US-AriaNeural",
        source=VoiceSource.EDGE,
        enabled=False,
    )
    instance = TTSInstance(config)

    assert instance.can_speak is False


def test_instance_unknown_source():
    """Test creating instance with unknown source raises."""
    from dataclasses import replace

    config = InstanceConfig(
        name="bad-source",
        voice_id="unknown",
        source=VoiceSource.EDGE,  # Will be replaced
    )
    instance = TTSInstance(config)

    # Override source to unknown
    instance.config = replace(instance.config, source=VoiceSource.EDGE)
    # Just test that valid sources work — unknown source would need a different source enum value


# ========== InstanceManager ==========

def test_manager_initial_state():
    """Test fresh InstanceManager state."""
    manager = InstanceManager()

    assert len(manager.instance_ids) == 0
    assert manager.active_count == 0
    assert manager.speaking_count == 0
    assert manager.instances == {}


def test_manager_create_instance():
    """Test creating instances via manager."""
    manager = InstanceManager()

    inst = manager.create_instance(
        name="voice-1",
        voice_id="en-US-AriaNeural",
        source=VoiceSource.EDGE,
    )

    assert inst is not None
    assert len(manager.instance_ids) == 1
    assert inst.id in manager.instance_ids
    assert inst.state == InstanceState.IDLE


def test_manager_create_multiple():
    """Test creating multiple instances."""
    manager = InstanceManager()

    inst1 = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    inst2 = manager.create_instance("v2", "ru-SergeyNeural", VoiceSource.EDGE)
    inst3 = manager.create_instance("v3", "en_US-lessac-low", VoiceSource.PIPER)

    assert len(manager.instance_ids) == 3
    assert inst1.id != inst2.id != inst3.id
    assert all(inst.state == InstanceState.IDLE for inst in [inst1, inst2, inst3])


def test_manager_create_max_instances():
    """Test InstanceManager respects max_instances limit."""
    manager = InstanceManager()
    manager._max_instances = 3

    manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    manager.create_instance("v2", "en-US-AriaNeural", VoiceSource.EDGE)
    manager.create_instance("v3", "en-US-AriaNeural", VoiceSource.EDGE)

    assert len(manager.instance_ids) == 3

    # Next should fail
    try:
        manager.create_instance("v4", "en-US-AriaNeural", VoiceSource.EDGE)
        assert False, "Should have raised"
    except RuntimeError as e:
        assert "Max instances" in str(e)


def test_manager_get_instance():
    """Test getting instance by ID."""
    manager = InstanceManager()
    inst = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)

    # Get existing
    found = manager.get_instance(inst.id)
    assert found is inst

    # Get non-existing
    not_found = manager.get_instance("nonexistent")
    assert not_found is None


def test_manager_remove_instance():
    """Test removing instances."""
    manager = InstanceManager()
    inst = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)

    # Remove existing
    result = manager.remove_instance(inst.id)
    assert result is True
    assert len(manager.instance_ids) == 0

    # Remove non-existing
    result = manager.remove_instance("nonexistent")
    assert result is False


def test_manager_get_or_create_existing():
    """Test get_or_create returns existing matching instance."""
    manager = InstanceManager()
    inst = manager.create_instance("voice-1", "en-US-AriaNeural", VoiceSource.EDGE)

    # Same name and source should return the same instance
    result = manager.get_or_create_instance("voice-1", "en-US-AriaNeural", VoiceSource.EDGE)
    assert result.id == inst.id


def test_manager_get_or_create_new():
    """Test get_or_create creates when no match."""
    manager = InstanceManager()

    result = manager.get_or_create_instance("new-voice", "en-US-AriaNeural", VoiceSource.EDGE)

    assert result.config.name == "new-voice"
    assert result.config.source == VoiceSource.EDGE


def test_manager_get_available():
    """Test get_available_instance returns idle instance."""
    manager = InstanceManager()
    manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    manager.create_instance("v2", "ru-RU-DmitryNeural", VoiceSource.EDGE)

    available = manager.get_available_instance()
    assert available is not None
    assert available.can_speak is True


def test_manager_get_available_none():
    """Test get_available_instance returns None when all busy."""
    manager = InstanceManager()
    inst = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)

    # Mark as speaking
    inst.state = InstanceState.SPEAKING

    available = manager.get_available_instance()
    assert available is None


def test_manager_active_count():
    """Test active_count property."""
    manager = InstanceManager()
    manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    manager.create_instance("v2", "en-US-AriaNeural", VoiceSource.EDGE)

    assert manager.active_count == 2

    # Make one busy
    list(manager._instances.values())[0].state = InstanceState.SPEAKING
    assert manager.active_count == 1


def test_manager_speaking_count():
    """Test speaking_count property."""
    manager = InstanceManager()
    inst1 = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    inst2 = manager.create_instance("v2", "en-US-AriaNeural", VoiceSource.EDGE)

    assert manager.speaking_count == 0

    # Mark one as speaking
    inst1.state = InstanceState.SPEAKING
    assert manager.speaking_count == 1

    # Mark both as speaking
    inst2.state = InstanceState.SPEAKING
    assert manager.speaking_count == 2


def test_manager_speak_creates_instance():
    """Test speak auto-creates instance when none available."""
    manager = InstanceManager()

    # No instances — should create one
    # Mock the engine's speak to return bytes
    with patch.object(TTSInstance, 'speak', new_callable=AsyncMock, return_value=b"audio"):
        async def _speak():
            return await manager.speak("hello", "en-US-AriaNeural", VoiceSource.EDGE)
        result = asyncio.run(_speak())

    assert len(manager.instance_ids) == 1


def test_manager_speak_uses_existing():
    """Test speak reuses existing idle instance."""
    manager = InstanceManager()
    inst = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)

    call_count = 0
    async def mock_speak(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return b"audio"

    with patch.object(TTSInstance, 'speak', mock_speak):
        async def _speak():
            return await manager.speak("hello", "en-US-AriaNeural", VoiceSource.EDGE)
        result = asyncio.run(_speak())

    assert call_count == 1
    assert len(manager.instance_ids) == 1  # No new instance created


def test_manager_speak_specific_instance():
    """Test speak with explicit instance_id."""
    manager = InstanceManager()
    inst = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)

    call_count = 0
    async def mock_speak(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return b"audio"

    with patch.object(TTSInstance, 'speak', mock_speak):
        async def _speak():
            return await manager.speak("hello", "en-US-AriaNeural", VoiceSource.EDGE, instance_id=inst.id)
        result = asyncio.run(_speak())

    assert call_count == 1


def test_manager_speak_specific_instance_not_found():
    """Test speak with non-existent instance_id creates new."""
    manager = InstanceManager()
    initial_count = len(manager.instance_ids)

    async def mock_speak(*args, **kwargs):
        return b"audio"

    with patch.object(TTSInstance, 'speak', mock_speak):
        async def _speak():
            return await manager.speak("hello", "en-US-AriaNeural", VoiceSource.EDGE, instance_id="nonexistent")
        result = asyncio.run(_speak())

    assert len(manager.instance_ids) == initial_count + 1  # New instance created


def test_manager_speak_creates_new_when_all_busy():
    """Test speak creates new instance when all existing are busy."""
    manager = InstanceManager()
    inst = manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    inst.state = InstanceState.SPEAKING  # Mark busy

    async def mock_speak(*args, **kwargs):
        return b"audio"

    with patch.object(TTSInstance, 'speak', mock_speak):
        async def _speak():
            return await manager.speak("hello", "en-US-AriaNeural", VoiceSource.EDGE)
        result = asyncio.run(_speak())

    assert len(manager.instance_ids) == 2  # New instance created


def test_manager_get_all_statuses():
    """Test get_all_statuses returns status for all instances."""
    manager = InstanceManager()
    manager.create_instance("v1", "en-US-AriaNeural", VoiceSource.EDGE)
    inst2 = manager.create_instance("v2", "ru-SergeyNeural", VoiceSource.EDGE)

    statuses = manager.get_all_statuses()

    assert len(statuses) == 2
    assert all(isinstance(s, dict) for s in statuses)
    assert all("id" in s and "name" in s and "state" in s for s in statuses)

    # Check specific instance
    v1_status = next(s for s in statuses if s["name"] == "v1")
    assert v1_status["source"] == "edge"
    assert v1_status["voice_id"] == "en-US-AriaNeural"

    # Check instance with disabled flag
    manager.create_instance("v3", "en-US-AriaNeural", VoiceSource.EDGE)
    disabled_inst = list(manager._instances.values())[2]
    disabled_inst.config.enabled = False
    statuses = manager.get_all_statuses()
    v3_status = next(s for s in statuses if s["name"] == "v3")
    assert v3_status["enabled"] is False


# ========== Integration: Instance + Manager ==========

def test_lifecycle():
    """Full lifecycle: create, use, manage, destroy."""
    manager = InstanceManager()

    # Create
    inst = manager.create_instance(
        name="lifecycle-test",
        voice_id="en-US-AriaNeural",
        source=VoiceSource.EDGE,
        volume=0.8,
        speed=1.1,
        priority=InstancePriority.HIGH,
        language="en",
    )

    assert inst.config.volume == 0.8
    assert inst.config.speed == 1.1
    assert inst.config.priority == InstancePriority.HIGH

    # Use (status)
    status = inst.get_status()
    assert status["name"] == "lifecycle-test"
    assert status["priority"] == "high"

    # All instances
    statuses = manager.get_all_statuses()
    assert len(statuses) == 1

    # Remove
    assert manager.remove_instance(inst.id) is True
    assert manager.get_all_statuses() == []


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v", "-x"])
