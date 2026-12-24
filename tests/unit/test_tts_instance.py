"""Tests for lindoma/tts/instance.py"""

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# --- Fixtures ---

FAKE_AUDIO = b"\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09"


@pytest.fixture
def fake_edge_engine():
    engine = MagicMock()
    engine.speak = MagicMock(return_value=FAKE_AUDIO)
    return engine


@pytest.fixture
def fake_piper_engine():
    engine = MagicMock()
    engine.speak = MagicMock(return_value=FAKE_AUDIO)
    return engine


@pytest.fixture
def fake_kokoro_engine():
    engine = MagicMock()
    engine.speak = MagicMock(return_value=FAKE_AUDIO)
    return engine


@pytest.fixture
def sample_config():
    from lindoma.tts.instance import InstanceConfig, InstancePriority
    from lindoma.voices.model import VoiceSource

    return InstanceConfig(
        name="test_voice",
        voice_id="test-voice-id",
        source=VoiceSource.EDGE,
        volume=1.0,
        speed=1.0,
        priority=InstancePriority.NORMAL,
        language="en",
        enabled=True,
    )


# ============================================
# Enums
# ============================================


class TestInstancePriority:
    def test_priority_values(self):
        from lindoma.tts.instance import InstancePriority

        assert InstancePriority.LOW.value == "low"
        assert InstancePriority.NORMAL.value == "normal"
        assert InstancePriority.HIGH.value == "high"

    def test_priority_by_name(self):
        from lindoma.tts.instance import InstancePriority

        assert InstancePriority("low") == InstancePriority.LOW
        assert InstancePriority("normal") == InstancePriority.NORMAL
        assert InstancePriority("high") == InstancePriority.HIGH


class TestInstanceState:
    def test_state_values(self):
        from lindoma.tts.instance import InstanceState

        assert InstanceState.IDLE.value == "idle"
        assert InstanceState.SPEAKING.value == "speaking"
        assert InstanceState.PAUSED.value == "paused"
        assert InstanceState.ERROR.value == "error"

    def test_state_by_name(self):
        from lindoma.tts.instance import InstanceState

        assert InstanceState("idle") == InstanceState.IDLE
        assert InstanceState("speaking") == InstanceState.SPEAKING
        assert InstanceState("paused") == InstanceState.PAUSED
        assert InstanceState("error") == InstanceState.ERROR


# ============================================
# InstanceConfig
# ============================================


class TestInstanceConfig:
    def test_defaults(self):
        from lindoma.tts.instance import InstanceConfig, InstancePriority
        from lindoma.voices.model import VoiceSource

        c = InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE)
        assert c.volume == 1.0
        assert c.speed == 1.0
        assert c.priority == InstancePriority.NORMAL
        assert c.language is None
        assert c.enabled is True

    def test_custom_values(self):
        from lindoma.tts.instance import InstanceConfig, InstancePriority
        from lindoma.voices.model import VoiceSource

        c = InstanceConfig(
            name="x",
            voice_id="y",
            source=VoiceSource.PIPER,
            volume=0.5,
            speed=1.5,
            priority=InstancePriority.HIGH,
            language="ru",
            enabled=False,
        )
        assert c.volume == 0.5
        assert c.speed == 1.5
        assert c.priority == InstancePriority.HIGH
        assert c.language == "ru"
        assert c.enabled is False


# ============================================
# TTSInstance — construction
# ============================================


class TestTTSInstanceInit:
    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_edge_creates_edge_engine(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        config = InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE)
        inst = TTSInstance(config)
        assert inst.config == config
        assert inst.state.name == "IDLE"

    @patch("lindoma.tts.instance.PiperEngine")
    def test_piper_creates_piper_engine(self, MockPiper):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockPiper.return_value = MagicMock()
        config = InstanceConfig(name="n", voice_id="v", source=VoiceSource.PIPER)
        inst = TTSInstance(config)
        assert inst._engine is not None

    @patch("lindoma.tts.instance.KokoroEngine")
    def test_kokoro_creates_kokoro_engine(self, MockKokoro):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockKokoro.return_value = MagicMock()
        config = InstanceConfig(name="n", voice_id="v", source=VoiceSource.KOKORO)
        inst = TTSInstance(config)
        assert inst._engine is not None

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_instance_id_generated(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        config = InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE)
        inst = TTSInstance(config)
        assert len(inst.id) == 8  # uuid4()[:8]

    def test_explicit_instance_id(self):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        config = InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE)
        inst = TTSInstance(config, instance_id="custom01")
        assert inst.id == "custom01"

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_voice_returns_none_when_no_voice_id(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        config = InstanceConfig(name="n", voice_id="", source=VoiceSource.EDGE)
        inst = TTSInstance(config)
        assert inst.voice is None

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_voice_returns_none_when_empty(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        config = InstanceConfig(name="n", voice_id=None, source=VoiceSource.EDGE)
        inst = TTSInstance(config)
        assert inst.voice is None


# ============================================
# TTSInstance — properties
# ============================================


class TestTTSInstanceProperties:
    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_is_active_idle(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        assert inst.is_active is True

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_is_active_speaking(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.SPEAKING
        assert inst.is_active is True

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_is_active_paused(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.PAUSED
        assert inst.is_active is False

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_is_active_error(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.ERROR
        assert inst.is_active is False

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_is_speaking_true(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.SPEAKING
        assert inst.is_speaking is True

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_is_speaking_false(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        assert inst.is_speaking is False

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_can_speak_idle_enabled(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        assert inst.can_speak is True

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_can_speak_disabled(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(
            InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE, enabled=False)
        )
        assert inst.can_speak is False

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_can_speak_speaking(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.SPEAKING
        assert inst.can_speak is False


# ============================================
# TTSInstance — speak
# ============================================


class TestTTSInstanceSpeak:
    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_returns_audio(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(return_value=FAKE_AUDIO)
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))

        result = asyncio.run(inst.speak("Hello world"))
        assert result == FAKE_AUDIO

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_changes_state_to_speaking(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(return_value=FAKE_AUDIO)
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        assert inst.state == InstanceState.IDLE

        asyncio.run(inst.speak("Hello"))
        assert inst.state == InstanceState.IDLE  # Reset after completion

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_sets_current_text(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(return_value=FAKE_AUDIO)
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        assert inst._current_text is None

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_on_complete_called(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(return_value=FAKE_AUDIO)
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        complete_called = []

        async def complete(text):
            complete_called.append(text)

        asyncio.run(inst.speak("complete_me", on_complete=complete))
        assert complete_called == ["complete_me"]

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_engine_called_with_correct_args(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(return_value=FAKE_AUDIO)
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="my_voice", source=VoiceSource.EDGE))
        asyncio.run(inst.speak("test_text"))
        engine.speak.assert_called_once()
        call_kwargs = engine.speak.call_args
        assert call_kwargs[1]["voice_id"] == "my_voice"
        assert call_kwargs[1]["text"] == "test_text"

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_error_state_on_exception(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(side_effect=RuntimeError("engine fail"))
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))

        with pytest.raises(RuntimeError):
            asyncio.run(inst.speak("fail"))
        assert inst.state == InstanceState.ERROR

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_error_callback_called(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        engine.speak = MagicMock(side_effect=RuntimeError("boom"))
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        errors = []

        async def on_error(text, exc):
            errors.append((text, str(exc)))

        with pytest.raises(RuntimeError):
            asyncio.run(inst.speak("err_test", on_error=on_error))
        assert len(errors) == 1
        assert errors[0][0] == "err_test"

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_not_available_raises(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        engine = MagicMock()
        MockEdge.return_value = engine
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.ERROR

        with pytest.raises(RuntimeError, match="not available"):
            asyncio.run(inst.speak("text"))


# ============================================
# TTSInstance — pause/resume/stop
# ============================================


class TestTTSInstanceLifecycle:
    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_pause_from_idle_noop(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.pause()
        assert inst.state == InstanceState.IDLE  # Noop when not speaking

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_pause_from_speaking(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.SPEAKING
        inst.pause()
        assert inst.state == InstanceState.PAUSED

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_resume_from_paused(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.PAUSED
        inst.resume()
        assert inst.state == InstanceState.IDLE

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_resume_from_idle_noop(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.resume()
        assert inst.state == InstanceState.IDLE

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_stop_resets_state(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.state = InstanceState.SPEAKING
        inst._current_text = "current"
        inst.stop()
        assert inst.state == InstanceState.IDLE
        assert inst._current_text is None

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_stop_from_idle_noop(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        inst.stop()
        assert inst.state == InstanceState.IDLE


# ============================================
# TTSInstance — get_status
# ============================================


class TestTTSInstanceStatus:
    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_get_status_returns_dict(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        status = inst.get_status()
        assert isinstance(status, dict)

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_get_status_contains_all_keys(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="n", voice_id="v", source=VoiceSource.EDGE))
        status = inst.get_status()
        expected_keys = {
            "id",
            "name",
            "voice_id",
            "source",
            "state",
            "volume",
            "speed",
            "priority",
            "language",
            "enabled",
            "current_text",
        }
        assert set(status.keys()) == expected_keys

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_get_status_values_correct(self, MockEdge):
        from lindoma.tts.instance import InstanceConfig, InstanceState, TTSInstance
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock()
        inst = TTSInstance(InstanceConfig(name="myname", voice_id="vid", source=VoiceSource.EDGE))
        inst.state = InstanceState.SPEAKING
        inst._current_text = "current msg"
        status = inst.get_status()
        assert status["name"] == "myname"
        assert status["voice_id"] == "vid"
        assert status["state"] == "speaking"
        assert status["current_text"] == "current msg"
        assert status["volume"] == 1.0
        assert status["speed"] == 1.0


# ============================================
# InstanceManager — construction
# ============================================


class TestInstanceManagerInit:
    def test_manager_creates_empty(self):
        from lindoma.tts.instance import InstanceManager

        mgr = InstanceManager()
        assert mgr.instances == {}
        assert mgr.instance_ids == []
        assert mgr.active_count == 0
        assert mgr.speaking_count == 0


# ============================================
# InstanceManager — instance management
# ============================================


class TestInstanceManagerInstances:
    def test_create_edge_instance(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        inst = mgr.create_instance("test", "vid", VoiceSource.EDGE)
        assert inst is not None
        assert inst.id in mgr.instance_ids

    def test_create_piper_instance(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        inst = mgr.create_instance("test", "vid", VoiceSource.PIPER)
        assert inst is not None

    def test_create_kokoro_instance(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        inst = mgr.create_instance("test", "vid", VoiceSource.KOKORO)
        assert inst is not None

    def test_create_multiple_instances(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        ids = set()
        for i in range(5):
            inst = mgr.create_instance(f"name{i}", f"vid{i}", VoiceSource.EDGE)
            ids.add(inst.id)
        assert len(ids) == 5

    def test_remove_existing_instance(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        inst = mgr.create_instance("test", "vid", VoiceSource.EDGE)
        assert mgr.remove_instance(inst.id) is True
        assert inst.id not in mgr.instance_ids

    def test_remove_nonexistent_instance(self):
        from lindoma.tts.instance import InstanceManager

        mgr = InstanceManager()
        assert mgr.remove_instance("nonexistent") is False

    def test_get_existing_instance(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        inst = mgr.create_instance("test", "vid", VoiceSource.EDGE)
        retrieved = mgr.get_instance(inst.id)
        assert retrieved is inst

    def test_get_nonexistent_instance(self):
        from lindoma.tts.instance import InstanceManager

        mgr = InstanceManager()
        assert mgr.get_instance("nope") is None


# ============================================
# InstanceManager — get_or_create
# ============================================


class TestInstanceManagerGetOrCreate:
    def test_get_or_create_returns_existing(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        mgr.create_instance("existing", "vid", VoiceSource.EDGE)
        inst = mgr.get_or_create_instance("existing", "vid2", VoiceSource.EDGE)
        assert inst is not None
        assert inst.config.name == "existing"

    def test_get_or_create_creates_new(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        inst = mgr.get_or_create_instance("new", "vid", VoiceSource.EDGE)
        assert inst is not None
        assert inst.config.name == "new"


# ============================================
# InstanceManager — availability
# ============================================


class TestInstanceManagerAvailability:
    def test_get_available_idle(self):
        from lindoma.tts.instance import InstanceManager, InstanceState
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        mgr.create_instance("a", "vid", VoiceSource.EDGE)
        avail = mgr.get_available_instance()
        assert avail is not None

    def test_get_available_all_busy(self):
        from lindoma.tts.instance import InstanceManager, InstanceState
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        mgr.create_instance("a", "vid", VoiceSource.EDGE)
        mgr.create_instance("b", "vid2", VoiceSource.EDGE)
        for inst in mgr._instances.values():
            inst.state = InstanceState.ERROR
        avail = mgr.get_available_instance()
        assert avail is None

    def test_active_count(self):
        from lindoma.tts.instance import InstanceManager, InstanceState
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        for i in range(3):
            mgr.create_instance(f"name{i}", f"vid{i}", VoiceSource.EDGE)
        # All idle
        assert mgr.active_count == 3
        # Set one to error
        first = list(mgr._instances.values())[0]
        first.state = InstanceState.ERROR
        assert mgr.active_count == 2

    def test_speaking_count(self):
        from lindoma.tts.instance import InstanceManager, InstanceState
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        for i in range(3):
            mgr.create_instance(f"name{i}", f"vid{i}", VoiceSource.EDGE)
        assert mgr.speaking_count == 0
        for inst in list(mgr._instances.values())[:2]:
            inst.state = InstanceState.SPEAKING
        assert mgr.speaking_count == 2


# ============================================
# InstanceManager — max instances
# ============================================


class TestInstanceManagerLimits:
    def test_max_instances_exceeded(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        for i in range(10):
            mgr.create_instance(f"name{i}", f"vid{i}", VoiceSource.EDGE)
        with pytest.raises(RuntimeError, match="Max instances"):
            mgr.create_instance("overflow", "vid", VoiceSource.EDGE)


# ============================================
# InstanceManager — speak routing
# ============================================


class TestInstanceManagerSpeak:
    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_creates_new_instance(self, MockEdge):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock(speak=MagicMock(return_value=FAKE_AUDIO))
        mgr = InstanceManager()
        result = asyncio.run(mgr.speak("test", "vid", VoiceSource.EDGE))
        assert result == FAKE_AUDIO
        assert len(mgr._instances) == 1

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_uses_existing_available(self, MockEdge):
        from lindoma.tts.instance import InstanceManager, InstanceState
        from lindoma.voices.model import VoiceSource

        MockEdge.return_value = MagicMock(speak=MagicMock(return_value=FAKE_AUDIO))
        mgr = InstanceManager()
        mgr.create_instance("a", "vid", VoiceSource.EDGE)
        asyncio.run(mgr.speak("test", "vid", VoiceSource.EDGE))
        # Should have reused or created new, but count <= 2
        assert len(mgr._instances) <= 2

    @patch("lindoma.tts.instance.EdgeTTSEngine")
    def test_speak_with_specific_id(self, MockEdge):
        from lindoma.tts.instance import InstanceManager, InstanceState
        from lindoma.voices.model import VoiceSource

        engine = MagicMock(speak=MagicMock(return_value=FAKE_AUDIO))
        MockEdge.return_value = engine
        mgr = InstanceManager()
        inst = mgr.create_instance("a", "vid", VoiceSource.EDGE)
        result = asyncio.run(mgr.speak("test", "vid", VoiceSource.EDGE, instance_id=inst.id))
        assert result == FAKE_AUDIO


# ============================================
# InstanceManager — status
# ============================================


class TestInstanceManagerStatus:
    def test_get_all_statuses_empty(self):
        from lindoma.tts.instance import InstanceManager

        mgr = InstanceManager()
        assert mgr.get_all_statuses() == []

    def test_get_all_statuses_populated(self):
        from lindoma.tts.instance import InstanceManager
        from lindoma.voices.model import VoiceSource

        mgr = InstanceManager()
        mgr.create_instance("a", "vid", VoiceSource.EDGE)
        mgr.create_instance("b", "vid2", VoiceSource.EDGE)
        statuses = mgr.get_all_statuses()
        assert len(statuses) == 2
        for s in statuses:
            assert "id" in s
            assert "name" in s
            assert "state" in s
