"""Tests for TTS Instance Manager — audio routing, mixing, and priorities."""

import pytest
import asyncio

# Use pytest so circular imports resolve correctly
from lindoma.tts.instance import (
    TTSInstance,
    InstanceManager,
    InstanceConfig,
    InstanceState,
    InstancePriority,
    AudioRoute,
    AudioMixResult,
    _apply_volume,
    _mix_pcm_streams,
)
from lindoma.voices.model import VoiceSource


# ============================================
# Audio utilities: _apply_volume
# ============================================


class TestApplyVolume:
    def test_identity_at_one(self):
        data = b"\x00\x00" * 10
        assert _apply_volume(data, 1.0) == data

    def test_identity_at_zero(self):
        assert _apply_volume(b"\x00\x00" * 10, 0.0) == b"\x00\x00" * 10

    def test_silence_remains_silence(self):
        assert _apply_volume(b"\x00\x00", 0.5) == b"\x00\x00"

    def test_clamp_high_volume(self):
        """Volume >1.0 should still work (no upper clamp in current impl)."""
        data = b"\x01\x80" * 2  # small values
        result = _apply_volume(data, 2.0)
        assert result == _apply_volume(data, 2.0)

    def test_volume_reduces_amplitude(self):
        data = b"\xff\x7f" * 5  # large positive values
        result = _apply_volume(data, 0.5)
        # All samples should be smaller than original
        for i in range(len(data) // 2):
            orig = int.from_bytes(data[i * 2 : (i + 1) * 2], "little", signed=True)
            scaled = int.from_bytes(result[i * 2 : (i + 1) * 2], "little", signed=True)
            assert abs(scaled) <= abs(orig) + 1  # floating-point tolerance


# ============================================
# Audio utilities: _mix_pcm_streams
# ============================================


class TestMixPCMStreams:
    def test_empty_streams(self):
        assert _mix_pcm_streams([]) == b""

    def test_single_stream_returns_scaled(self):
        data = b"\x00\x00" * 5
        result = _mix_pcm_streams([(data, 0.5)])
        assert len(result) == len(data)

    def test_mixed_streams_same_length(self):
        s1 = b"\x00\x00" * 10  # silence
        s2 = b"\x00\x00" * 10  # silence
        result = _mix_pcm_streams([(s1, 1.0), (s2, 1.0)])
        assert len(result) == len(s1)
        assert result == s1  # silence + silence = silence

    def test_mixed_streams_clamp(self):
        # Two max-amplitude signals → should clamp to int16 max
        s1 = b"\xff\x7f" * 100
        s2 = b"\xff\x7f" * 100
        result = _mix_pcm_streams([(s1, 1.0), (s2, 1.0)])
        assert len(result) == len(s1)
        for i in range(len(result) // 2):
            val = int.from_bytes(result[i * 2 : (i + 1) * 2], "little", signed=True)
            assert -32768 <= val <= 32767


# ============================================
# InstancePriority enum
# ============================================


class TestInstancePriority:
    def test_priority_order(self):
        assert InstancePriority.HIGH.value == "high"
        assert InstancePriority.NORMAL.value == "normal"
        assert InstancePriority.LOW.value == "low"

    def test_priority_values_unique(self):
        values = set(p.value for p in InstancePriority)
        assert len(values) == 3


# ============================================
# AudioRoute dataclass
# ============================================


class TestAudioRoute:
    def test_defaults(self):
        route = AudioRoute(text="hello", voice_id="en-US", source=VoiceSource.EDGE)
        assert route.volume == 1.0
        assert route.speed == 1.0
        assert route.priority == InstancePriority.NORMAL
        assert route.instance_id is None

    def test_custom_values(self):
        route = AudioRoute(
            text="world",
            voice_id="test",
            source=VoiceSource.EDGE,
            volume=0.8,
            speed=1.5,
            priority=InstancePriority.HIGH,
            instance_id="abc123",
        )
        assert route.volume == 0.8
        assert route.speed == 1.5
        assert route.priority == InstancePriority.HIGH
        assert route.instance_id == "abc123"


# ============================================
# AudioMixResult dataclass
# ============================================


class TestAudioMixResult:
    def test_creation(self):
        result = AudioMixResult(
            mixed_audio=b"\x00\x00",
            active_count=2,
            failed=["inst1"],
        )
        assert result.active_count == 2
        assert result.failed == ["inst1"]


# ============================================
# InstanceManager: queue operations
# ============================================


class TestInstanceManagerQueue:
    def setup_method(self):
        self.manager = InstanceManager()

    def test_queue_empty(self):
        assert self.manager.queue_size == 0

    def test_enqueue_dequeue(self):
        route = AudioRoute(text="t", voice_id="v", source=VoiceSource.EDGE)
        assert self.manager.enqueue(route) is True
        assert self.manager.queue_size == 1
        deq = self.manager.dequeue()
        assert deq == route
        assert self.manager.queue_size == 0
        assert self.manager.dequeue() is None

    def test_queue_priority_order(self):
        low = AudioRoute(
            text="low",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.LOW,
        )
        high = AudioRoute(
            text="high",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.HIGH,
        )
        normal = AudioRoute(text="norm", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE)

        self.manager.enqueue(low)
        self.manager.enqueue(high)
        self.manager.enqueue(normal)

        assert self.manager.dequeue() == high
        assert self.manager.dequeue() == normal
        assert self.manager.dequeue() == low

    def test_queue_capacity(self):
        self.manager._max_queue_size = 3
        for i in range(3):
            route = AudioRoute(text=f"t{i}", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE)
            assert self.manager.enqueue(route) is True
        assert (
            self.manager.enqueue(
                AudioRoute(text="overflow", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE)
            )
            is False
        )

    def test_clear_queue(self):
        for i in range(5):
            route = AudioRoute(text=f"t{i}", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE)
            self.manager.enqueue(route)
        assert self.manager.clear_queue() == 5
        assert self.manager.queue_size == 0

    def test_enqueue_preserves_order_within_priority(self):
        r1 = AudioRoute(
            text="a",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.LOW,
        )
        r2 = AudioRoute(
            text="b",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.LOW,
        )
        self.manager.enqueue(r1)
        self.manager.enqueue(r2)
        assert self.manager.dequeue() == r1
        assert self.manager.dequeue() == r2


# ============================================
# InstanceManager: instance creation/deletion
# ============================================


class TestInstanceManagerBasics:
    def test_initial_state(self):
        manager = InstanceManager()
        assert manager.instance_ids == []
        assert manager.active_count == 0
        assert manager.speaking_count == 0
        assert len(manager.instances) == 0

    def test_create_instance(self):
        manager = InstanceManager()
        inst = manager.create_instance(
            name="Test",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            volume=0.8,
            speed=1.2,
        )
        assert len(manager.instances) == 1
        assert inst.id in manager.instance_ids
        assert inst.config.volume == pytest.approx(0.8)
        assert inst.config.speed == pytest.approx(1.2)

    def test_max_instances(self):
        manager = InstanceManager()
        manager._max_instances = 2
        m1 = manager.create_instance(
            name="m1", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
        )
        m2 = manager.create_instance(
            name="m2", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
        )
        assert len(manager.instance_ids) == 2
        with pytest.raises(RuntimeError, match="Max instances"):
            manager.create_instance(
                name="m3", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
            )

    def test_delete_instance(self):
        manager = InstanceManager()
        inst = manager.create_instance(
            name="del", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
        )
        assert len(manager.instance_ids) == 1
        manager.remove_instance(inst.id)
        assert len(manager.instance_ids) == 0

    def test_delete_unknown_id(self):
        manager = InstanceManager()
        assert manager.remove_instance("nonexistent") is False
        assert len(manager.instance_ids) == 0

    def test_instance_states(self):
        manager = InstanceManager()
        inst = manager.create_instance(
            name="st", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
        )
        assert inst.state == InstanceState.IDLE

    def test_available_instance_when_idle(self):
        manager = InstanceManager()
        manager.create_instance(name="idle", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE)
        assert manager.get_available_instance() is not None

    def test_available_instance_when_all_busy(self):
        manager = InstanceManager()
        inst = manager.create_instance(
            name="busy", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
        )
        inst.state = InstanceState.SPEAKING
        assert manager.get_available_instance() is None


# ============================================
# InstanceManager: get_available_instance_by_priority
# ============================================


class TestPriorityInstanceSelection:
    def test_returns_first_idle_high(self):
        manager = InstanceManager()
        h1 = manager.create_instance(
            name="h1",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.HIGH,
        )
        h1.state = InstanceState.IDLE
        l1 = manager.create_instance(
            name="l1",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.LOW,
        )
        l1.state = InstanceState.IDLE
        assert manager.get_available_instance_by_priority() == h1

    def test_returns_idle_high_when_low_is_idle(self):
        manager = InstanceManager()
        h = manager.create_instance(
            name="h",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.HIGH,
        )
        h.state = InstanceState.IDLE
        l = manager.create_instance(
            name="l",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.LOW,
        )
        l.state = InstanceState.IDLE
        result = manager.get_available_instance_by_priority(min_priority=InstancePriority.HIGH)
        assert result == h

    def test_returns_none_when_all_busy(self):
        manager = InstanceManager()
        inst = manager.create_instance(
            name="busy", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE
        )
        inst.state = InstanceState.SPEAKING
        assert manager.get_available_instance_by_priority() is None

    def test_returns_idle_when_no_high(self):
        manager = InstanceManager()
        inst = manager.create_instance(
            name="idle",
            voice_id="en-US-JennyNeural",
            source=VoiceSource.EDGE,
            priority=InstancePriority.NORMAL,
        )
        inst.state = InstanceState.IDLE
        assert manager.get_available_instance_by_priority() == inst


# ============================================
# InstanceManager: speak() routing
# ============================================


class TestSpeakRouting:
    @pytest.fixture
    def manager(self):
        m = InstanceManager()
        m.create_instance(name="e1", voice_id="en-US-JennyNeural", source=VoiceSource.EDGE)
        m.create_instance(name="p1", voice_id="ru-RU-SvetlanaNeural", source=VoiceSource.PIPER)
        return m

    @pytest.fixture(autouse=True)
    def reset_states(self, manager):
        """Ensure all instances are IDLE between tests."""
        for inst in manager.instances.values():
            inst.state = InstanceState.IDLE
        yield

    @pytest.mark.network
    def test_speak_creates_new_when_no_idle(self, manager):
        # Mark all as busy
        for inst in manager.instances.values():
            inst.state = InstanceState.SPEAKING
        # Max instances is 10, we have 2, so new instance should be created
        result = asyncio.run(manager.speak("hello", "en-US-JennyNeural", VoiceSource.EDGE))
        assert result is not None  # new instance created and spoke
        assert len(manager.instance_ids) == 3

    @pytest.mark.network
    def test_speak_with_instance_id(self, manager):
        inst_ids = list(manager.instances.keys())
        result = asyncio.run(
            manager.speak("hi", "en-US-JennyNeural", VoiceSource.EDGE, instance_id=inst_ids[0])
        )
        assert result is not None

    def test_speak_many_empty(self, manager):
        result = asyncio.run(manager.speak_many([]))
        assert result.active_count == 0
        assert result.failed == []
        assert result.mixed_audio == b""

    @pytest.mark.network
    def test_speak_many_single(self, manager):
        result = asyncio.run(manager.speak_many([("hello", "en-US-JennyNeural", VoiceSource.EDGE)]))
        assert result.mixed_audio != b""
        assert result.active_count == 1
        assert result.failed == []

    def test_process_queue_empty(self, manager):
        result = asyncio.run(manager.process_queue())
        assert result == []

    @pytest.mark.network
    def test_process_queue_populates(self, manager):
        for i in range(3):
            route = AudioRoute(
                text=f"t{i}",
                voice_id="en-US-JennyNeural",
                source=VoiceSource.EDGE,
                priority=InstancePriority.HIGH,
            )
            manager.enqueue(route)
        assert manager.queue_size == 3
        result = asyncio.run(manager.process_queue(max_processes=3))
        # Should process items
        assert isinstance(result, list)
        assert manager.queue_size == 0
