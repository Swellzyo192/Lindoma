"""Comprehensive tests for Stream Deck action handler (Block 4)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import asyncio
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from lindoma.streamdeck import DeckAction, DeckKeyState, DeckLayout, StreamDeckManager
from lindoma.streamdeck.actions import StreamDeckActionHandler

# ─── Helpers ───────────────────────────────────────────────────


def _make_deck(layout: DeckLayout = DeckLayout.OBS_CONTROL) -> StreamDeckManager:
    deck = StreamDeckManager()
    deck.apply_layout(layout)
    return deck


def _make_key(deck: StreamDeckManager, index: int = 0) -> DeckKeyState:
    return DeckKeyState(
        key_index=index, label="Test", param="scene1", action=DeckAction.SWITCH_SCENE
    )


def _make_handler(
    layout: DeckLayout = DeckLayout.OBS_CONTROL,
    has_obs: bool = True,
    has_tts: bool = True,
    api_base: str = "http://127.0.0.1:8080",
    mock_deck_methods: bool = True,
) -> StreamDeckActionHandler:
    deck = _make_deck(layout)
    obs = MagicMock() if has_obs else None
    tts = MagicMock() if has_tts else None
    handler = StreamDeckActionHandler(
        deck=deck, obs_connection=obs, tts_engine=tts, api_base_url=api_base
    )
    if mock_deck_methods:
        handler.deck.flash_key = MagicMock(return_value=True)
        handler.deck.update_queue_status = MagicMock(return_value=True)
    return handler


# ─── Init tests ────────────────────────────────────────────────


def test_handler_init_defaults():
    """Handler initializes with correct defaults."""
    handler = _make_handler()
    assert handler.deck is not None
    assert handler.obs is not None
    assert handler.tts is not None
    assert handler.registry is None
    assert handler.api_base == "http://127.0.0.1:8080"


def test_handler_custom_api_base():
    """Custom API base URL is respected."""
    handler = _make_handler(api_base="http://[::1]:9090")
    assert handler.api_base == "http://[::1]:9090"


def test_handler_trims_trailing_slash():
    """Trailing slash is stripped from API base."""
    handler = _make_handler(api_base="http://[::1]:9090/")
    assert handler.api_base == "http://[::1]:9090"


def test_handler_no_obs():
    """Handler works without OBS connection."""
    handler = _make_handler(has_obs=False)
    assert handler.obs is None


def test_handler_all_optional_deps():
    """Handler accepts all optional dependencies."""
    handler = _make_handler(has_obs=True, has_tts=True)
    assert handler.tts is not None


# ─── _register_all tests ──────────────────────────────────────


def test_register_all_obs_layout():
    """OBS_CONTROL layout: all 15 keys get callbacks."""
    handler = _make_handler(DeckLayout.OBS_CONTROL)
    handler._register_all()
    mapped = sum(1 for k in handler.deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15


def test_register_all_tts_layout():
    """TTS_QUEUE layout: all 15 keys get callbacks."""
    handler = _make_handler(DeckLayout.TTS_QUEUE)
    handler._register_all()
    mapped = sum(1 for k in handler.deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15


def test_register_all_mixed_layout():
    """MIXED layout: all 15 keys get callbacks."""
    handler = _make_handler(DeckLayout.MIXED)
    handler._register_all()
    mapped = sum(1 for k in handler.deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15


# ─── OBS handlers: switch_scene ────────────────────────────────


@pytest.mark.asyncio
async def test_switch_scene_with_obs():
    """Switch scene calls OBS client and API."""
    handler = _make_handler()
    handler.obs.set_current_program_scene = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 0)
    await handler._handle_switch_scene(key)

    handler.obs.set_current_program_scene.assert_awaited_once_with("scene1")
    handler.deck.flash_key.assert_called_once_with(0)


@pytest.mark.asyncio
async def test_switch_scene_no_obs():
    """Switch scene falls back to API when OBS is down."""
    handler = _make_handler(has_obs=False)
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 0)
        await handler._handle_switch_scene(key)
        mock_post.assert_called_once_with("/obs/scene/program", {"scene_name": "scene1"})


@pytest.mark.asyncio
async def test_switch_scene_no_param():
    """Switch scene with missing param returns None without calling flash_key."""
    handler = _make_handler()
    key = DeckKeyState(key_index=0, label="Test", param=None, action=DeckAction.SWITCH_SCENE)
    result = await handler._handle_switch_scene(key)
    assert result is None
    handler.deck.flash_key.assert_not_called()


@pytest.mark.asyncio
async def test_switch_scene_obs_error():
    """Switch scene handles OBS error gracefully."""
    handler = _make_handler()
    handler.obs.set_current_program_scene = AsyncMock(side_effect=RuntimeError("OBS timeout"))

    key = _make_key(handler.deck, 0)
    await handler._handle_switch_scene(key)
    handler.deck.flash_key.assert_called()


# ─── OBS handlers: toggle_stream ───────────────────────────────


@pytest.mark.asyncio
async def test_toggle_stream_start():
    """Toggle stream starts streaming."""
    handler = _make_handler()
    handler.obs.get_is_streaming = AsyncMock(return_value=False)
    handler.obs.start_stream = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 5)
    await handler._handle_toggle_stream(key)

    handler.obs.get_is_streaming.assert_called_once()
    handler.obs.start_stream.assert_awaited_once()
    handler.obs.stop_stream.assert_not_called()


@pytest.mark.asyncio
async def test_toggle_stream_stop():
    """Toggle stream stops streaming."""
    handler = _make_handler()
    handler.obs.get_is_streaming = AsyncMock(return_value=True)
    handler.obs.stop_stream = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 5)
    await handler._handle_toggle_stream(key)

    handler.obs.stop_stream.assert_awaited_once()
    handler.obs.start_stream.assert_not_called()


@pytest.mark.asyncio
async def test_toggle_stream_api_fallback():
    """Toggle stream calls API regardless of OBS status."""
    handler = _make_handler()
    handler.obs.get_is_streaming = AsyncMock(return_value=False)

    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 5)
        await handler._handle_toggle_stream(key)
        mock_post.assert_called_once_with("/obs/stream-toggle")


# ─── OBS handlers: toggle_recording ────────────────────────────


@pytest.mark.asyncio
async def test_toggle_recording_start():
    """Toggle recording starts recording."""
    handler = _make_handler()
    handler.obs.get_is_recording = AsyncMock(return_value=False)
    handler.obs.start_recording = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 6)
    await handler._handle_toggle_recording(key)

    handler.obs.start_recording.assert_awaited_once()


@pytest.mark.asyncio
async def test_toggle_recording_stop():
    """Toggle recording stops recording."""
    handler = _make_handler()
    handler.obs.get_is_recording = AsyncMock(return_value=True)
    handler.obs.stop_recording = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 6)
    await handler._handle_toggle_recording(key)

    handler.obs.stop_recording.assert_awaited_once()


# ─── OBS handlers: toggle_virtual_cam ──────────────────────────


@pytest.mark.asyncio
async def test_toggle_virtual_cam_start():
    """Toggle virtual cam starts."""
    handler = _make_handler()
    handler.obs.get_is_virtcam_active = AsyncMock(return_value=False)
    handler.obs.start_virtual_cam = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 7)
    await handler._handle_toggle_virtual_cam(key)
    handler.obs.start_virtual_cam.assert_awaited_once()


@pytest.mark.asyncio
async def test_toggle_virtual_cam_stop():
    """Toggle virtual cam stops."""
    handler = _make_handler()
    handler.obs.get_is_virtcam_active = AsyncMock(return_value=True)
    handler.obs.stop_virtual_cam = AsyncMock(return_value=None)

    key = _make_key(handler.deck, 7)
    await handler._handle_toggle_virtual_cam(key)
    handler.obs.stop_virtual_cam.assert_awaited_once()


# ─── OBS handlers: mute_mic / toggle_mute ──────────────────────


@pytest.mark.asyncio
async def test_mute_mic():
    """Mute mic calls correct API endpoint."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 8)
        await handler._handle_mute_mic(key)
        mock_post.assert_called_once_with("/obs/mute-toggle")


@pytest.mark.asyncio
async def test_toggle_mute():
    """Toggle all audio mute calls correct API endpoint."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 9)
        await handler._handle_toggle_mute(key)
        mock_post.assert_called_once_with("/obs/audio-toggle")


# ─── OBS handlers: media play/pause/stop ───────────────────────


@pytest.mark.asyncio
async def test_media_play():
    """Play media calls correct API endpoint."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = DeckKeyState(key_index=10, label="Media", param="music", action=DeckAction.PLAY_MEDIA)
        await handler._handle_media(key, "play")
        mock_post.assert_called_once_with("/obs/media/play", {"input": "music"})


@pytest.mark.asyncio
async def test_media_pause():
    """Pause media calls correct API endpoint."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = DeckKeyState(
            key_index=11, label="Media", param="music", action=DeckAction.PAUSE_MEDIA
        )
        await handler._handle_media(key, "pause")
        mock_post.assert_called_once_with("/obs/media/media_pause", {"input": "music"})


@pytest.mark.asyncio
async def test_media_stop():
    """Stop media calls correct API endpoint."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = DeckKeyState(key_index=12, label="Media", param="music", action=DeckAction.STOP_MEDIA)
        await handler._handle_media(key, "stop")
        mock_post.assert_called_once_with("/obs/media/media_stop", {"input": "music"})


@pytest.mark.asyncio
async def test_media_no_param():
    """Media handler returns None when param is missing."""
    handler = _make_handler()
    key = DeckKeyState(key_index=10, label="Media", param=None, action=DeckAction.PLAY_MEDIA)
    result = await handler._handle_media(key, "play")
    assert result is None
    handler.deck.flash_key.assert_not_called()


# ─── TTS handlers: speak ───────────────────────────────────────


@pytest.mark.asyncio
async def test_speak_selected():
    """Speak selected text calls /tts/speak."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 0)
        key.action = DeckAction.SPEAK_SELECTED
        await handler._handle_speak_selected(key)
        mock_post.assert_called_once_with("/tts/speak")
        handler.deck.flash_key.assert_called_once()


@pytest.mark.asyncio
async def test_speak_prompt_with_text():
    """Speak prompt returns text from key-event API and speaks it."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        mock_json.return_value = {"text": "Hello world"}
        key = _make_key(handler.deck, 1)
        key.action = DeckAction.SPEAK_PROMPT
        await handler._handle_speak_prompt(key)
        mock_json.assert_any_call("/obs/key-event", {"action": "speak_prompt"})
        mock_json.assert_any_call("/tts/speak", {"text": "Hello world"})


@pytest.mark.asyncio
async def test_speak_prompt_no_text():
    """Speak prompt does nothing when key-event returns no text."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        mock_json.return_value = {"text": ""}
        key = _make_key(handler.deck, 1)
        key.action = DeckAction.SPEAK_PROMPT
        await handler._handle_speak_prompt(key)
        # Second call to /tts/speak should not happen
        calls = [c[0][0] for c in mock_json.call_args_list]
        assert "/tts/speak" not in calls


# ─── TTS handlers: queue control ───────────────────────────────


@pytest.mark.asyncio
async def test_queue_play():
    """Queue play resumes and updates deck status."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 2)
        key.action = DeckAction.QUEUE_PLAY
        await handler._handle_queue_play(key)
        mock_post.assert_called_once_with("/queue/play")
        handler.deck.update_queue_status.assert_called_once_with(0, True)


@pytest.mark.asyncio
async def test_queue_pause():
    """Queue pause pauses and updates deck status."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 3)
        key.action = DeckAction.QUEUE_PAUSE
        await handler._handle_queue_pause(key)
        mock_post.assert_called_once_with("/queue/pause")
        handler.deck.update_queue_status.assert_called_once_with(0, False)


@pytest.mark.asyncio
async def test_queue_stop():
    """Queue stop calls API."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 4)
        key.action = DeckAction.QUEUE_STOP
        await handler._handle_queue_stop(key)
        mock_post.assert_called_once_with("/queue/stop")


@pytest.mark.asyncio
async def test_queue_clear():
    """Queue clear calls API."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 5)
        key.action = DeckAction.QUEUE_CLEAR
        await handler._handle_queue_clear(key)
        mock_post.assert_called_once_with("/queue/clear")


# ─── TTS handlers: volume / speed ──────────────────────────────


@pytest.mark.asyncio
async def test_volume_up():
    """Volume up calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        key = _make_key(handler.deck, 6)
        key.action = DeckAction.VOLUME_UP
        await handler._handle_volume_up(key)
        mock_json.assert_called_once_with("/volume/up")


@pytest.mark.asyncio
async def test_volume_down():
    """Volume down calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        key = _make_key(handler.deck, 7)
        key.action = DeckAction.VOLUME_DOWN
        await handler._handle_volume_down(key)
        mock_json.assert_called_once_with("/volume/down")


@pytest.mark.asyncio
async def test_speed_up():
    """Speed up calls correct API with positive delta."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        key = _make_key(handler.deck, 8)
        key.action = DeckAction.SPEED_UP
        await handler._handle_speed_up(key)
        mock_json.assert_called_once_with("/tts/speed", {"delta": 0.1})


@pytest.mark.asyncio
async def test_speed_down():
    """Speed down calls correct API with negative delta."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        key = _make_key(handler.deck, 9)
        key.action = DeckAction.SPEED_DOWN
        await handler._handle_speed_down(key)
        mock_json.assert_called_once_with("/tts/speed", {"delta": -0.1})


# ─── TTS handlers: select_voice ────────────────────────────────


@pytest.mark.asyncio
async def test_select_voice():
    """Select voice calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        key = DeckKeyState(
            key_index=10, label="Voice", param="en-US-AvaNeural", action=DeckAction.SELECT_VOICE
        )
        await handler._handle_select_voice(key)
        mock_json.assert_called_once_with("/voice/select", {"voice_id": "en-US-AvaNeural"})


@pytest.mark.asyncio
async def test_select_voice_no_param():
    """Select voice returns None when param is missing."""
    handler = _make_handler()
    key = DeckKeyState(key_index=10, label="Voice", param=None, action=DeckAction.SELECT_VOICE)
    result = await handler._handle_select_voice(key)
    assert result is None
    handler.deck.flash_key.assert_not_called()


# ─── UI handlers ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_open_queue_panel():
    """Open queue panel calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 13)
        key.action = DeckAction.OPEN_QUEUE_PANEL
        await handler._handle_open_queue_panel(key)
        mock_post.assert_called_once_with("/ui/queue-panel")


@pytest.mark.asyncio
async def test_open_settings():
    """Open settings calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 14)
        key.action = DeckAction.OPEN_SETTINGS
        await handler._handle_open_settings(key)
        mock_post.assert_called_once_with("/ui/settings")


@pytest.mark.asyncio
async def test_reload_config():
    """Reload config calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = _make_key(handler.deck, 14)
        key.action = DeckAction.RELOAD_CONFIG
        await handler._handle_reload_config(key)
        mock_post.assert_called_once_with("/config/reload")


# ─── HTTP helpers ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_api_post_success():
    """_api_post makes a request without raising."""
    handler = _make_handler()
    with patch("aiohttp.ClientSession") as MockSession:
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        MockSession.return_value = mock_session
        mock_session.post = MagicMock(return_value=AsyncMock())
        await handler._api_post("/test", {"key": "val"})
        MockSession.assert_called_once()


@pytest.mark.asyncio
async def test_api_post_timeout():
    """_api_post handles timeout without crashing."""
    handler = _make_handler()
    with patch("aiohttp.ClientSession") as MockSession:
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(side_effect=TimeoutError())
        mock_session.__aexit__ = AsyncMock(return_value=None)
        MockSession.return_value = mock_session
        await handler._api_post("/test")  # should not raise


@pytest.mark.asyncio
async def test_api_json_success():
    """_api_json returns parsed JSON on success."""
    handler = _make_handler(mock_deck_methods=False)
    mock_resp = AsyncMock()
    mock_resp.content_type = "application/json"
    mock_resp.headers = {}
    chunks = MagicMock()
    chunks.__aiter__.return_value = [b'{"status": "ok"}']
    mock_resp.content.iter_chunked = MagicMock(return_value=chunks)
    mock_resp.status = 200
    mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_resp.__aexit__ = AsyncMock(return_value=None)

    mock_session = AsyncMock()
    mock_session.post = MagicMock(return_value=mock_resp)
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=None)

    with patch("aiohttp.ClientSession", return_value=mock_session):
        result = await handler._api_json("/test")
        assert result == {"status": "ok"}


@pytest.mark.asyncio
async def test_api_json_failure():
    """_api_json returns empty dict on failure."""
    handler = _make_handler()
    with patch("aiohttp.ClientSession") as MockSession:
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(side_effect=RuntimeError("fail"))
        mock_session.__aexit__ = AsyncMock(return_value=None)
        MockSession.return_value = mock_session
        result = await handler._api_json("/test")
        assert result == {}


# ─── Integration: key press dispatch ───────────────────────────


def test_key_state_dataclass():
    """DeckKeyState has expected attributes."""
    key = DeckKeyState(key_index=5, label="Test", action=DeckAction.SPEAK_SELECTED)
    assert key.key_index == 5
    assert key.label == "Test"
    assert key.action == DeckAction.SPEAK_SELECTED
    assert key.image_path is None
    assert key.is_touched is False
    assert key.color == "white"
    assert key.on_press is None
    assert key.on_release is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
