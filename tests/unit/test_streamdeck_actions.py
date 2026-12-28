"""Comprehensive tests for Stream Deck action handler (Block 4)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import asyncio
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from lindoma.streamdeck import DeckAction, DeckKeyState, DeckLayout, StreamDeckManager
from lindoma.streamdeck.actions import StreamDeckActionHandler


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


def test_handler_init_defaults():
    """Handler initializes with correct defaults."""
    handler = StreamDeckActionHandler(
        deck=_make_deck(), obs_connection=MagicMock(), tts_engine=MagicMock()
    )
    assert handler.deck is not None
    assert handler.obs is not None
    assert handler.tts is not None
    assert handler.registry is None
    assert handler.api_base == "http://127.0.0.1:8080"


def test_handler_custom_api_base():
    """Custom API base URL is respected."""
    handler = _make_handler(api_base="http://localhost:9090")
    assert handler.api_base == "http://localhost:9090"


def test_handler_trims_trailing_slash():
    """Trailing slash is stripped from API base."""
    handler = _make_handler(api_base="http://localhost:9090/")
    assert handler.api_base == "http://localhost:9090"


def test_handler_no_obs():
    """Handler works without OBS connection."""
    handler = _make_handler(has_obs=False)
    assert handler.obs is None


def test_register_all_obs_layout():
    """OBS_CONTROL layout: all 15 keys get callbacks."""
    handler = _make_handler(DeckLayout.OBS_CONTROL)
    mapped = sum(1 for k in handler.deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15


def test_register_all_tts_layout():
    """TTS_QUEUE layout: all 15 keys get callbacks."""
    handler = _make_handler(DeckLayout.TTS_QUEUE)
    mapped = sum(1 for k in handler.deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15


def test_register_all_mixed_layout():
    """MIXED layout: all 15 keys get callbacks."""
    handler = _make_handler(DeckLayout.MIXED)
    mapped = sum(1 for k in handler.deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15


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
async def test_switch_scene_obs_error():
    """Switch scene handles OBS error gracefully."""
    handler = _make_handler()
    handler.obs.set_current_program_scene = AsyncMock(side_effect=RuntimeError("OBS timeout"))

    key = _make_key(handler.deck, 0)
    await handler._handle_switch_scene(key)
    handler.deck.flash_key.assert_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [False, True])
@pytest.mark.parametrize(
    ("output", "query", "path"),
    [
        ("stream", "get_is_streaming", "stream"),
        ("recording", "get_is_recording", "recording"),
        ("virtual_cam", "get_is_virtcam_active", "virtcam"),
    ],
)
async def test_toggle_output(output: str, query: str, path: str, *, active: bool) -> None:
    """The output is switched to the opposite state and the server is told."""
    called, not_called = f"start_{output}", f"stop_{output}"
    if active:
        called, not_called = not_called, called
    handler = _make_handler()
    obs = MagicMock()
    setattr(obs, query, AsyncMock(return_value=active))
    setattr(obs, called, AsyncMock())
    handler.obs = obs

    with patch.object(handler, "_api_post") as mock_post:
        await getattr(handler, f"_handle_toggle_{output}")(_make_key(handler.deck, 5))

    getattr(obs, query).assert_called_once()
    getattr(obs, called).assert_awaited_once()
    getattr(obs, not_called).assert_not_called()
    mock_post.assert_called_once_with(f"/obs/{path}-toggle")


@pytest.mark.asyncio
async def test_toggle_output_tells_server_when_obs_fails() -> None:
    handler = _make_handler()
    obs = MagicMock()
    obs.get_is_streaming = AsyncMock(side_effect=RuntimeError("OBS timeout"))
    handler.obs = obs

    with patch.object(handler, "_api_post") as mock_post:
        await handler._handle_toggle_stream(_make_key(handler.deck, 5))

    mock_post.assert_called_once_with("/obs/stream-toggle")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler_name", "api", "request_args", "status"),
    [
        ("mute_mic", "_api_post", ("/obs/mute-toggle",), None),
        ("toggle_mute", "_api_post", ("/obs/audio-toggle",), None),
        ("speak_selected", "_api_post", ("/tts/speak",), None),
        ("queue_play", "_api_post", ("/queue/play",), True),
        ("queue_pause", "_api_post", ("/queue/pause",), False),
        ("queue_stop", "_api_post", ("/queue/stop",), None),
        ("queue_clear", "_api_post", ("/queue/clear",), None),
        ("open_queue_panel", "_api_post", ("/ui/queue-panel",), None),
        ("open_settings", "_api_post", ("/ui/settings",), None),
        ("reload_config", "_api_post", ("/config/reload",), None),
        ("volume_up", "_api_json", ("/volume/up",), None),
        ("volume_down", "_api_json", ("/volume/down",), None),
        ("speed_up", "_api_json", ("/tts/speed", {"delta": 0.1}), None),
        ("speed_down", "_api_json", ("/tts/speed", {"delta": -0.1}), None),
    ],
)
async def test_key_sends_request(
    handler_name: str, api: str, request_args: tuple[object, ...], *, status: bool | None
) -> None:
    handler = _make_handler()
    with (
        patch.object(handler, api) as mock_api,
        patch.object(handler.deck, "flash_key") as flash,
        patch.object(handler.deck, "update_queue_status") as update,
    ):
        await getattr(handler, f"_handle_{handler_name}")(_make_key(handler.deck, 3))
    mock_api.assert_called_once_with(*request_args)
    flash.assert_called_once_with(3)
    if status is not None:
        update.assert_called_once_with(0, status)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "method"), [("play", "play"), ("pause", "media_pause"), ("stop", "media_stop")]
)
async def test_media(command: str, method: str) -> None:
    handler = _make_handler()
    with patch.object(handler, "_api_post") as mock_post:
        key = DeckKeyState(key_index=10, label="Media", param="music")
        await handler._handle_media(key, command)
    mock_post.assert_called_once_with(f"/obs/media/{method}", {"input": "music"})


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
        calls = [c[0][0] for c in mock_json.call_args_list]
        assert "/tts/speak" not in calls


@pytest.mark.asyncio
async def test_select_voice() -> None:
    """Select voice calls correct API."""
    handler = _make_handler()
    with patch.object(handler, "_api_json") as mock_json:
        key = DeckKeyState(key_index=10, label="Voice", param="en-US-AvaNeural")
        await handler._handle_select_voice(key)
        mock_json.assert_called_once_with("/voice/select", {"voice_id": "en-US-AvaNeural"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler_name", "extra"),
    [("switch_scene", ()), ("media", ("play",)), ("select_voice", ())],
)
async def test_key_without_param_does_nothing(handler_name: str, extra: tuple[str, ...]) -> None:
    handler = _make_handler()
    key = DeckKeyState(key_index=0, label="Test")
    assert await getattr(handler, f"_handle_{handler_name}")(key, *extra) is None
    handler.deck.flash_key.assert_not_called()


@pytest.mark.asyncio
async def test_api_post_success():
    """_api_post makes a request without raising."""
    handler = _make_handler()
    with patch("aiohttp.ClientSession") as MockSession:
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        MockSession.return_value = mock_session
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
    mock_resp.json = AsyncMock(return_value={"status": "ok"})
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
