"""Exercise real entry points without opening a network connection."""

import asyncio
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, Mock, patch

import pytest

from lindoma import user_paths
from lindoma.chat.listeners import TwitchListener, YouTubeListener
from lindoma.core import model_transport, twitch_auth, twitch_pkce
from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.ui.appearance import AppearanceSection


def _profile(raw: bytes) -> Path:
    path = user_paths.current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


@pytest.mark.parametrize(
    "raw",
    [
        b'{"privacy":{"offline":true}}',
        b'{"privacy":null}',
        b'{"privacy":{"offline":"true"}}',
        b'{"privacy":{"offline":1}}',
        b'{"privacy":{"refresh_edge_on_start":1}}',
        b"[]",
        b"{",
        b"\xff",
    ],
)
def test_existing_profile_blocks_cloud_and_transfers(raw: bytes) -> None:
    path = _profile(raw)
    engine = EdgeTTSEngine()
    with (
        patch.object(engine, "_stream_mp3", new_callable=AsyncMock) as speech,
        patch.object(engine, "_fetch_raw_voices") as catalog,
        patch.object(model_transport, "build_opener") as transport,
        patch.object(twitch_auth.httpx, "post") as oauth,
        patch.object(twitch_pkce, "_CallbackServer") as callback,
    ):
        with pytest.raises(PermissionError):
            engine.speak("test phrase", "en-US-AriaNeural")
        with pytest.raises(PermissionError):
            engine.refresh_voices()
        with pytest.raises(PermissionError):
            model_transport.open_trusted("https://example.invalid", frozenset({"example.invalid"}))
        with pytest.raises(PermissionError):
            twitch_auth.request_token({})
        with pytest.raises(PermissionError):
            twitch_pkce.sign_in("synthetic", lambda _url: None)
        speech.assert_not_called()
        catalog.assert_not_called()
        transport.assert_not_called()
        oauth.assert_not_called()
        callback.assert_not_called()
    assert path.read_bytes() == raw


def test_offline_blocks_platform_listeners_before_connections() -> None:
    _profile(b'{"privacy":{"offline":true}}')
    twitch = TwitchListener()
    youtube = Mock(side_effect=AssertionError("unexpected YouTube connection"))
    module = ModuleType("pytchat")
    with (
        patch.object(twitch, "_resolve_credentials") as credentials,
        patch.object(module, "create", youtube, create=True),
        patch.dict(sys.modules, {"pytchat": module}),
    ):
        with pytest.raises(PermissionError):
            asyncio.run(twitch.connect("synthetic"))
        with pytest.raises(PermissionError):
            asyncio.run(YouTubeListener().connect("abcdefghijk"))
        credentials.assert_not_called()
        youtube.assert_not_called()


def test_online_opt_in_preserves_explicit_action() -> None:
    _profile(b'{"privacy":{"offline":false}}')
    engine = EdgeTTSEngine()
    with patch.object(engine, "_fetch_raw_voices", return_value=[]) as catalog:
        assert engine.refresh_voices() == []
        catalog.assert_called_once()


def test_appearance_shows_saved_policy_and_can_explicitly_change_it() -> None:
    path = _profile(b'{"privacy":{"offline":true,"refresh_edge_on_start":false}}')
    panel = AppearanceSection()
    assert panel.offline.isChecked()
    assert panel.offline.isEnabled()
    panel.offline.click()
    from lindoma.core.privacy import offline_enabled

    assert not offline_enabled()
    assert b"refresh_edge_on_start" in path.read_bytes()


def test_malformed_policy_is_not_silently_disabled() -> None:
    raw = b'{"privacy":{"offline":"true"}}'
    path = _profile(raw)
    panel = AppearanceSection()
    assert panel.offline.isChecked()
    assert not panel.offline.isEnabled()
    panel.offline.click()
    assert path.read_bytes() == raw


def test_offline_blocks_portable_browser_setup_and_rvc(tmp_path: Path) -> None:
    from lindoma.core import setup_twitch, voice_effect

    _profile(b'{"privacy":{"offline":true}}')
    with (
        patch.object(setup_twitch, "_browser_sign_in") as browser,
        patch.object(setup_twitch, "_device_sign_in") as device,
        patch.object(setup_twitch, "_check_storage"),
        patch.object(voice_effect, "_send_until") as rvc,
    ):
        assert (
            setup_twitch.run_browser_setup(
                "synthetic", env_path=tmp_path / ".env", assume_yes=True, gui=True
            )
            != 0
        )
        assert (
            asyncio.run(
                setup_twitch.run_setup(
                    "synthetic", env_path=tmp_path / ".env", assume_yes=True, gui=True
                )
            )
            != 0
        )
        with pytest.raises(voice_effect.EffectError):
            voice_effect.list_models(voice_effect.EffectSettings.port)
        browser.assert_not_called()
        device.assert_not_called()
        rvc.assert_not_called()


def test_offline_download_cannot_call_injected_opener(tmp_path: Path) -> None:
    _profile(b'{"privacy":{"offline":true}}')
    opener = Mock(side_effect=AssertionError("unexpected artifact request"))
    with pytest.raises(PermissionError):
        model_transport.stream_artifact(
            "https://example.invalid/model",
            tmp_path / "model",
            origins=frozenset({"example.invalid"}),
            url_opener=opener,
        )
    opener.assert_not_called()
    assert not (tmp_path / "model").exists()
