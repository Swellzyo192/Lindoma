"""Tests for OBS trigger engine: events, actions, triggers, and engine."""

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch
from unittest.mock import call as mock_call

import pytest

from lindoma.obs import (
    OBSAction,
    OBSEvent,
    OBSTrigger,
    OBSTriggerEngine,
    TriggerAction,
    create_default_triggers,
)

# ============================================================
# OBSEvent Enum
# ============================================================


class TestOBSEvent:
    """Tests for OBSEvent enum."""

    def test_all_events_have_values(self):
        """Every enum member must have a non-empty string value."""
        for event in OBSEvent:
            assert isinstance(event.value, str)
            assert len(event.value) > 0

    def test_stream_events(self):
        """Stream start/stop events exist."""
        assert OBSEvent.STREAM_START.value == "StreamStart"
        assert OBSEvent.STREAM_STOP.value == "StreamStop"

    def test_recording_events(self):
        """Recording events exist."""
        assert OBSEvent.RECORDING_START.value == "RecordingStart"
        assert OBSEvent.RECORDING_STOP.value == "RecordingStop"

    def test_transition_events(self):
        """Transition events exist."""
        assert OBSEvent.TRANSITION_START.value == "TransitionStart"
        assert OBSEvent.TRANSITION_STOP.value == "TransitionStop"
        assert OBSEvent.TRANSITION_END.value == "TransitionEnded"

    def test_scene_events(self):
        """Scene-related events exist."""
        assert OBSEvent.CURRENT_SCENE_CHANGED.value == "CurrentProgramSceneChanged"
        assert OBSEvent.SCENE_LIST_CHANGED.value == "SceneListChanged"
        assert OBSEvent.SCENE_ITEM_ACTIVE.value == "SceneItemActiveChanged"

    def test_media_events(self):
        """Media events exist."""
        assert OBSEvent.MEDIA_START.value == "MediaStart"
        assert OBSEvent.MEDIA_STOP.value == "MediaStop"
        assert OBSEvent.MEDIA_RESTART.value == "MediaRestart"

    def test_output_events(self):
        """Output events exist."""
        assert OBSEvent.OUTPUT_START.value == "OutputStart"
        assert OBSEvent.OUTPUT_STOP.value == "OutputStop"

    def test_virtualcam_events(self):
        """Virtual camera events exist."""
        assert OBSEvent.VIRTUALCAM_START.value == "VirtualCamStart"
        assert OBSEvent.VIRTUALCAM_STOP.value == "VirtualCamStop"

    def test_source_events(self):
        """Source activation events exist."""
        assert OBSEvent.SOURCE_ACTIVATED.value == "SourceActivated"
        assert OBSEvent.SOURCE_DEACTIVATED.value == "SourceDeactivated"

    def test_filter_events(self):
        """Filter events exist."""
        assert OBSEvent.FILTER_ADDED.value == "FilterAdded"
        assert OBSEvent.FILTER_REMOVED.value == "FilterRemoved"

    def test_input_volume_event(self):
        """Input volume event exists."""
        assert OBSEvent.INPUT_VOLUME.value == "InputVolumeChanged"


# ============================================================
# TriggerAction Enum
# ============================================================


class TestTriggerAction:
    """Tests for TriggerAction enum."""

    def test_speak_action(self):
        assert TriggerAction.SPEAK.value == "speak"

    def test_speak_text_action(self):
        assert TriggerAction.SPEAK_TEXT.value == "speak_text"

    def test_scene_action(self):
        assert TriggerAction.SWITCH_SCENE.value == "switch_scene"

    def test_media_action(self):
        assert TriggerAction.TOGGLE_MEDIA.value == "toggle_media"

    def test_queue_actions(self):
        assert TriggerAction.CLEAR_QUEUE.value == "clear_queue"
        assert TriggerAction.PAUSE_QUEUE.value == "pause_queue"
        assert TriggerAction.RESUME_QUEUE.value == "resume_queue"

    def test_flash_action(self):
        assert TriggerAction.FLASH_SCENE.value == "flash_scene"


# ============================================================
# OBSAction
# ============================================================


class TestOBSActionValidation:
    """Tests for OBSAction dataclass and validation."""

    def test_speak_action_valid(self):
        action = OBSAction(TriggerAction.SPEAK, {"text": "hello", "voice": "test"})
        ok, msg = action.validate()
        assert ok is True

    def test_speak_text_action_requires_text(self):
        action = OBSAction(TriggerAction.SPEAK_TEXT, {"voice": "test"})
        ok, msg = action.validate()
        assert ok is False
        assert "text" in msg

    def test_speak_text_action_requires_voice(self):
        action = OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hello"})
        ok, msg = action.validate()
        assert ok is False
        assert "voice" in msg

    def test_speak_text_action_valid(self):
        action = OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hello", "voice": "test"})
        ok, msg = action.validate()
        assert ok is True

    def test_switch_scene_requires_scene(self):
        action = OBSAction(TriggerAction.SWITCH_SCENE, {})
        ok, msg = action.validate()
        assert ok is False
        assert "scene" in msg

    def test_switch_scene_valid(self):
        action = OBSAction(TriggerAction.SWITCH_SCENE, {"scene": "TestScene"})
        ok, msg = action.validate()
        assert ok is True

    def test_toggle_media_requires_media_name(self):
        action = OBSAction(TriggerAction.TOGGLE_MEDIA, {})
        ok, msg = action.validate()
        assert ok is False
        assert "media_name" in msg

    def test_toggle_media_valid(self):
        action = OBSAction(TriggerAction.TOGGLE_MEDIA, {"media_name": "Background Music"})
        ok, msg = action.validate()
        assert ok is True

    def test_flash_scene_requires_scene(self):
        action = OBSAction(TriggerAction.FLASH_SCENE, {"revert_scene": "Base"})
        ok, msg = action.validate()
        assert ok is False
        assert "scene" in msg

    def test_flash_scene_requires_revert(self):
        action = OBSAction(TriggerAction.FLASH_SCENE, {"scene": "Flash"})
        ok, msg = action.validate()
        assert ok is False
        assert "revert_scene" in msg

    def test_flash_scene_valid(self):
        action = OBSAction(TriggerAction.FLASH_SCENE, {"scene": "Flash", "revert_scene": "Base"})
        ok, msg = action.validate()
        assert ok is True

    def test_clear_queue_valid(self):
        action = OBSAction(TriggerAction.CLEAR_QUEUE, {})
        ok, msg = action.validate()
        assert ok is True

    def test_pause_resume_valid(self):
        for act in (TriggerAction.PAUSE_QUEUE, TriggerAction.RESUME_QUEUE):
            action = OBSAction(act, {})
            ok, msg = action.validate()
            assert ok is True


# ============================================================
# OBSTrigger
# ============================================================


class TestOBSTrigger:
    """Tests for OBSTrigger dataclass."""

    def test_trigger_defaults(self):
        t = OBSTrigger(
            id="test_trigger",
            name="Test Trigger",
            event=OBSEvent.STREAM_START,
            actions=[],
        )
        assert t.enabled is True
        assert t.cooldown == 0.0
        assert t.condition is None

    def test_trigger_with_cooldown(self):
        t = OBSTrigger(
            id="test",
            name="Test",
            event=OBSEvent.STREAM_STOP,
            actions=[],
            cooldown=30.0,
        )
        assert t.cooldown == 30.0

    def test_trigger_with_condition(self):
        t = OBSTrigger(
            id="test",
            name="Test",
            event=OBSEvent.CURRENT_SCENE_CHANGED,
            actions=[],
            condition="Stream",
        )
        assert t.condition == "Stream"

    def test_trigger_disable(self):
        t = OBSTrigger(
            id="test",
            name="Test",
            event=OBSEvent.STREAM_START,
            actions=[],
        )
        t.enabled = False
        assert t.enabled is False

    def test_trigger_multiple_actions(self):
        actions = [
            OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "ru-RU-DmitryNeural"}),
            OBSAction(TriggerAction.CLEAR_QUEUE, {}),
        ]
        t = OBSTrigger(
            id="test",
            name="Test",
            event=OBSEvent.STREAM_START,
            actions=actions,
        )
        assert len(t.actions) == 2


# ============================================================
# OBSTriggerEngine
# ============================================================


class TestOBSTriggerEngineBasic:
    """Tests for OBSTriggerEngine initialization and basic operations."""

    def test_engine_creates_with_empty_triggers(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        assert engine.triggers == {}
        assert engine._enabled is True
        assert engine._last_fired == {}

    def test_engine_with_settings(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs, settings={"key": "value"})
        assert engine.settings == {"key": "value"}

    def test_engine_no_settings(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs, settings=None)
        assert engine.settings == {}

    def test_engine_creates_empty_handlers(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        assert engine._action_handlers == {}

    def test_register_handler(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        handler = MagicMock()
        engine.register_handler(TriggerAction.SPEAK, handler)
        assert engine._action_handlers[TriggerAction.SPEAK] == handler

    def test_register_multiple_handlers(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        h1 = MagicMock()
        h2 = MagicMock()
        engine.register_handler(TriggerAction.SPEAK, h1)
        engine.register_handler(TriggerAction.SWITCH_SCENE, h2)
        assert engine._action_handlers[TriggerAction.SPEAK] == h1
        assert engine._action_handlers[TriggerAction.SWITCH_SCENE] == h2

    def test_get_trigger_existing(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        engine.triggers["t1"] = trigger  # bypass validate
        assert engine.get_trigger("t1") == trigger

    def test_get_trigger_missing(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        assert engine.get_trigger("nonexistent") is None


class TestOBSTriggerEngineAddRemove:
    """Tests for adding and removing triggers."""

    def test_add_trigger_with_empty_actions(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(id="t1", name="T1", event=OBSEvent.STREAM_START, actions=[])
        result = engine.add_trigger(trigger)
        assert result is False, "Empty actions should fail validation"

    def test_add_valid_trigger(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        result = engine.add_trigger(trigger)
        assert result is True
        assert "t1" in engine.triggers

    def test_add_valid_trigger_registers_obs_handler(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        engine.add_trigger(trigger)
        assert obs.on.called

    def test_add_trigger_with_on_call(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        engine.add_trigger(trigger)
        # Verify on() was called with the event and a handler
        obs.on.assert_called_once()
        args = obs.on.call_args[0]
        assert args[0] == OBSEvent.STREAM_START
        assert callable(args[1])

    def test_add_trigger_with_invalid_action(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        # OBSAction with SPEAK_TEXT but missing text
        action = OBSAction(TriggerAction.SPEAK_TEXT, {"voice": "test"})
        trigger = OBSTrigger(id="t1", name="T1", event=OBSEvent.STREAM_START, actions=[action])
        result = engine.add_trigger(trigger)
        assert result is False

    def test_remove_existing_trigger(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        engine.triggers["t1"] = trigger
        result = engine.remove_trigger("t1")
        assert result is True
        assert "t1" not in engine.triggers

    def test_remove_missing_trigger(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        result = engine.remove_trigger("nonexistent")
        assert result is False

    def test_list_triggers_empty(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        assert engine.list_triggers() == []

    def test_list_triggers_populated(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "hi"})],
            cooldown=10.0,
        )
        engine.triggers["t1"] = trigger  # bypass validate
        result = engine.list_triggers()
        assert len(result) == 1
        entry = result[0]
        assert entry["id"] == "t1"
        assert entry["name"] == "T1"
        assert entry["event"] == "StreamStart"
        assert entry["cooldown"] == 10.0
        assert entry["enabled"] is True


class TestOBSTriggerEngineEnableDisable:
    """Tests for enable/disable all functionality."""

    def test_enable_all(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        engine.disable_all()
        assert engine._enabled is False
        engine.enable_all()
        assert engine._enabled is True

    def test_disable_all(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        engine.disable_all()
        assert engine._enabled is False

    def test_disable_re_enables(self):
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        engine.disable_all()
        engine.enable_all()
        assert engine._enabled is True


class TestOBSTriggerEngineCooldown:
    """Tests for trigger cooldown mechanism."""

    def test_trigger_fires_without_cooldown(self):
        """Trigger should fire when no cooldown."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
            cooldown=0.0,
        )
        engine.triggers["t1"] = trigger

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        asyncio.run(engine._on_event(trigger, {}))
        assert fired is True

    def test_trigger_cooldown_blocks_firing(self):
        """Trigger should NOT fire within cooldown period."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
            cooldown=10.0,
        )
        engine.triggers["t1"] = trigger

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        # Fire once to set _last_fired
        asyncio.run(engine._on_event(trigger, {}))
        assert fired is True
        fired = False

        # Fire again immediately — should be blocked
        asyncio.run(engine._on_event(trigger, {}))
        assert fired is False

    def test_trigger_respects_enabled_flag(self):
        """Trigger with enabled=False should not fire."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
        )
        trigger.enabled = False
        engine.triggers["t1"] = trigger

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        asyncio.run(engine._on_event(trigger, {}))
        assert fired is False

    def test_engine_disabled_blocks_all(self):
        """When engine is disabled, no triggers fire."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
        )
        engine.triggers["t1"] = trigger
        engine.disable_all()

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        asyncio.run(engine._on_event(trigger, {}))
        assert fired is False

        # Re-enable and it should work
        engine.enable_all()
        asyncio.run(engine._on_event(trigger, {}))
        assert fired is True


class TestOBSTriggerEngineCondition:
    """Tests for scene condition matching in triggers."""

    def test_condition_matches(self):
        """Trigger with matching condition should fire."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.CURRENT_SCENE_CHANGED,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
            condition="Stream",
        )
        engine.triggers["t1"] = trigger

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        asyncio.run(engine._on_event(trigger, {}))
        assert fired is True

    def test_condition_mismatches(self):
        """Trigger with non-matching condition should not fire."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Game")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.CURRENT_SCENE_CHANGED,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
            condition="Stream",
        )
        engine.triggers["t1"] = trigger

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        asyncio.run(engine._on_event(trigger, {}))
        assert fired is False

    def test_no_condition_always_matches(self):
        """Trigger without condition fires on any scene."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="AnyScene")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.CURRENT_SCENE_CHANGED,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
        )
        engine.triggers["t1"] = trigger

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        asyncio.run(engine._on_event(trigger, {}))
        assert fired is True

    def test_get_current_scene_called_with_condition(self):
        """When condition set, engine calls obs.get_current_scene."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.CURRENT_SCENE_CHANGED,
            actions=[OBSAction(TriggerAction.SPEAK_TEXT, {"text": "hi", "voice": "test"})],
            condition="Stream",
        )
        engine.triggers["t1"] = trigger

        async def handler(trigger, action):
            pass

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)
        asyncio.run(engine._on_event(trigger, {}))
        obs.get_current_scene.assert_called_once()


# ============================================================
# Default Triggers
# ============================================================


class TestCreateDefaultTriggers:
    """Tests for create_default_triggers factory."""

    def test_returns_engine(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        assert isinstance(engine, OBSTriggerEngine)

    def test_has_stream_start_greeting(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("stream_start_greeting")
        assert trigger is not None
        assert trigger.event == OBSEvent.STREAM_START
        assert trigger.cooldown == 30.0

    def test_has_stream_stop_farewell(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("stream_stop_farewell")
        assert trigger is not None
        assert trigger.event == OBSEvent.STREAM_STOP
        assert trigger.cooldown == 60.0

    def test_has_scene_change_announce(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("scene_change_announce")
        assert trigger is not None
        assert trigger.event == OBSEvent.CURRENT_SCENE_CHANGED

    def test_has_recording_start_notify(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("recording_start_notify")
        assert trigger is not None
        assert trigger.event == OBSEvent.RECORDING_START

    def test_default_triggers_have_speak_text_actions(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        for tid in ("stream_start_greeting", "stream_stop_farewell"):
            trigger = engine.get_trigger(tid)
            assert trigger is not None
            assert len(trigger.actions) >= 1
            assert trigger.actions[0].action == TriggerAction.SPEAK_TEXT

    def test_default_triggers_have_voices(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("stream_start_greeting")
        params = trigger.actions[0].params
        assert "voice" in params
        assert params["voice"] == "ru-RU-DmitryNeural"

    def test_default_triggers_validate_cleanly(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        for tid, trigger in engine.triggers.items():
            ok, err = trigger.validate()
            assert ok is True, f"Trigger {tid} failed validation: {err}"

    def test_default_triggers_enabled_by_default(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        for trigger in engine.triggers.values():
            assert trigger.enabled is True

    def test_default_count(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        assert len(engine.triggers) == 4

    def test_default_trigger_with_settings(self):
        obs = MagicMock()
        engine = create_default_triggers(obs, settings={"custom": True})
        assert engine.settings == {"custom": True}


# ============================================================
# _execute_action (action dispatch)
# ============================================================


class TestExecuteActions:
    """Tests for _execute_action dispatch logic."""

    @pytest.mark.asyncio
    async def test_custom_handler_called(self):
        """Registered handler should be invoked for custom handlers."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.SPEAK, {"text": "hi"})
        handler = AsyncMock()
        engine.register_handler(TriggerAction.SPEAK, handler)

        await engine._execute_action(trigger, action)
        handler.assert_called_once_with(trigger, action)

    @pytest.mark.asyncio
    async def test_speak_action_logs(self):
        """SPEAK action should log when text and voice provided."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.SPEAK, {"text": "hello", "voice": "test", "volume": 0.8})

        with patch("lindoma.obs.logging.Logger.info") as mock_info:
            await engine._execute_action(trigger, action)
            mock_info.assert_called()

    @pytest.mark.asyncio
    async def test_speak_text_with_scene_placeholder(self):
        """SPEAK_TEXT with {scene_name} placeholder should expand."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(
            TriggerAction.SPEAK_TEXT, {"text": "Welcome to {scene_name}", "voice": "test"}
        )

        with patch("lindoma.obs.logging.Logger.info") as mock_info:
            await engine._execute_action(trigger, action)
            # Should have been called with expanded text
            mock_info.assert_called()
            # Verify get_current_scene was called
            obs.get_current_scene.assert_called_once()

    @pytest.mark.asyncio
    async def test_switch_scene_calls_obs(self):
        """SWITCH_SCENE should call obs.switch_scene."""
        obs = MagicMock()
        obs.switch_scene = AsyncMock(return_value=True)
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.SWITCH_SCENE, {"scene": "Game"})

        with patch("lindoma.obs.logging.Logger.info"):
            await engine._execute_action(trigger, action)
        obs.switch_scene.assert_called_once_with("Game")

    @pytest.mark.asyncio
    async def test_toggle_media_calls_obs(self):
        """TOGGLE_MEDIA should call obs.toggle_media_mute."""
        obs = MagicMock()
        obs.toggle_media_mute = AsyncMock(return_value=True)
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.TOGGLE_MEDIA, {"media_name": "Music"})

        with patch("lindoma.obs.logging.Logger.info"):
            await engine._execute_action(trigger, action)
        obs.toggle_media_mute.assert_called_once_with("Music")

    @pytest.mark.asyncio
    async def test_flash_scene_switches_and_reverts(self):
        """FLASH_SCENE should switch to target and revert."""
        obs = MagicMock()
        obs.switch_scene = AsyncMock(return_value=True)
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(
            TriggerAction.FLASH_SCENE,
            {"scene": "Flash", "revert_scene": "Base", "flash_duration": 0.0},
        )

        with (
            patch("lindoma.obs.logging.Logger.info"),
            patch("lindoma.obs.asyncio.sleep", new=AsyncMock()),
        ):
            await engine._execute_action(trigger, action)
        assert obs.switch_scene.call_count == 2

    @pytest.mark.asyncio
    async def test_clear_queue_logs_only(self):
        """CLEAR_QUEUE should just log, not call OBS."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.CLEAR_QUEUE, {})

        with patch("lindoma.obs.logging.Logger.info"):
            await engine._execute_action(trigger, action)
        obs.switch_scene.assert_not_called()

    @pytest.mark.asyncio
    async def test_pause_queue_logs_only(self):
        """PAUSE_QUEUE should just log."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.PAUSE_QUEUE, {})

        with patch("lindoma.obs.logging.Logger.info"):
            await engine._execute_action(trigger, action)

    @pytest.mark.asyncio
    async def test_resume_queue_logs_only(self):
        """RESUME_QUEUE should just log."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.RESUME_QUEUE, {})

        with patch("lindoma.obs.logging.Logger.info"):
            await engine._execute_action(trigger, action)

    @pytest.mark.asyncio
    async def test_unknown_action_does_nothing(self):
        """Unregistered action with no built-in handler should do nothing."""
        obs = MagicMock()
        engine = OBSTriggerEngine(obs)
        trigger = OBSTrigger(
            id="t1",
            name="T1",
            event=OBSEvent.STREAM_START,
            actions=[OBSAction(TriggerAction.SPEAK, {"text": "x"})],
        )
        action = OBSAction(TriggerAction.SPEAK_TEXT, {})

        # No handler registered, action invalid (no text/voice) — should not crash
        with patch("lindoma.obs.logging.Logger.info"):
            await engine._execute_action(trigger, action)


# ============================================================
# Integration: Default triggers fire correctly
# ============================================================


class TestDefaultTriggersIntegration:
    """Integration tests: default triggers fire correctly on events."""

    def test_stream_start_greeting_has_speak_action(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("stream_start_greeting")
        assert trigger is not None
        for action in trigger.actions:
            assert action.action == TriggerAction.SPEAK_TEXT
            assert "text" in action.params
            assert "voice" in action.params
            assert "volume" in action.params

    def test_stream_stop_farewell_has_speak_action(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("stream_stop_farewell")
        assert trigger is not None
        for action in trigger.actions:
            assert action.action == TriggerAction.SPEAK_TEXT

    def test_scene_change_announce_has_speak_action(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("scene_change_announce")
        assert trigger is not None
        for action in trigger.actions:
            assert action.action == TriggerAction.SPEAK_TEXT
            assert "{scene_name}" in action.params.get("text", "")

    def test_recording_start_notify_has_speak_action(self):
        obs = MagicMock()
        engine = create_default_triggers(obs)
        trigger = engine.get_trigger("recording_start_notify")
        assert trigger is not None
        for action in trigger.actions:
            assert action.action == TriggerAction.SPEAK_TEXT

    @pytest.mark.asyncio
    async def test_stream_start_greeting_fires(self):
        """Stream start should fire the greeting trigger."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        obs.switch_scene = AsyncMock(return_value=True)
        engine = create_default_triggers(obs)

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        # Fire the STREAM_START event
        stream_trigger = engine.get_trigger("stream_start_greeting")
        await engine._on_event(stream_trigger, {})
        assert fired is True

    @pytest.mark.asyncio
    async def test_stream_stop_farewell_fires(self):
        """Stream stop should fire the farewell trigger."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = create_default_triggers(obs)

        fired = False

        async def handler(trigger, action):
            nonlocal fired
            fired = True

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        stop_trigger = engine.get_trigger("stream_stop_farewell")
        await engine._on_event(stop_trigger, {})
        assert fired is True

    @pytest.mark.asyncio
    async def test_stream_start_fires_once_then_cooldown(self):
        """Stream start greeting should fire once, then respect cooldown."""
        obs = MagicMock()
        obs.get_current_scene = AsyncMock(return_value="Stream")
        engine = create_default_triggers(obs)

        fire_count = 0

        async def handler(trigger, action):
            nonlocal fire_count
            fire_count += 1

        engine.register_handler(TriggerAction.SPEAK_TEXT, handler)

        trigger = engine.get_trigger("stream_start_greeting")
        # First fire
        await engine._on_event(trigger, {})
        assert fire_count == 1

        # Second fire (within 30s cooldown)
        await engine._on_event(trigger, {})
        assert fire_count == 1  # still 1 due to cooldown

        # Advance time past cooldown
        engine._last_fired[trigger.id] = time.time() - 31
        await engine._on_event(trigger, {})
        assert fire_count == 2  # should fire again
