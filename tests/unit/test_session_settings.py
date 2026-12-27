"""The last session survives a restart of the desktop windows."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol
from unittest.mock import MagicMock

import pytest

from lindoma.core.runtime import DEFAULT_VOICE, VoiceOption
from lindoma.core.session_settings import SessionSettings, load_session, save_session
from lindoma.user_paths import current

if TYPE_CHECKING:
    from lindoma.ui.simple_mode import SimpleModeWindow


class MakeWindow(Protocol):
    def __call__(self, voices: tuple[str, ...] = ...) -> SimpleModeWindow: ...


def test_save_merges_and_keeps_other_settings(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"output_device": "Speakers"}), encoding="utf-8")
    save_session(path, channel="one", master_volume=30)
    save_session(path, channel="two")
    assert load_session(path) == SessionSettings(channel="two", master_volume=30)
    assert json.loads(path.read_text(encoding="utf-8"))["output_device"] == "Speakers"


@pytest.mark.parametrize(
    "raw", [[], {"platform": "kick", "channel": 5, "master_volume": 900}, {"master_volume": True}]
)
def test_malformed_values_fall_back(tmp_path, raw):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"session": raw}), encoding="utf-8")
    assert load_session(path) == SessionSettings()


@pytest.fixture
def make_window(monkeypatch):
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication

    from lindoma.core import audio_devices
    from lindoma.ui.simple_mode import SimpleModeWindow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda *a, **k: [])

    def make(voices=("a", "b", "c")):
        controller = MagicMock()
        controller.list_voices.return_value = [VoiceOption(v, v, "edge") for v in voices]
        window = SimpleModeWindow(controller)
        window._test_app = app
        return window

    return make


def test_window_restores_previous_session(make_window):
    first = make_window()
    first._platform_combo.setCurrentIndex(first._platform_combo.findData("youtube"))
    first._channel_edit.setText("streamer")
    first._video_id_edit.setText("abc123")
    first._voice_list.setCurrentRow(1)
    first._volume_slider.setValue(35)
    first.close()

    second = make_window()
    assert second._platform_combo.currentData() == "youtube"
    assert not second._video_id_edit.isHidden()
    assert second._channel_edit.text() == "streamer"
    assert second._video_id_edit.text() == "abc123"
    assert second._selected_voice_id() == "b"
    assert second._volume_slider.value() == 35
    second._controller.set_volume.assert_called_with(0.35)
    second.close()


@pytest.mark.parametrize("voices", [("a", "c"), ("a", DEFAULT_VOICE)])
def test_missing_voice_is_not_forgotten(make_window: MakeWindow, voices: tuple[str, ...]) -> None:
    save_session(voice_id="b")
    make_window(voices=voices).close()
    assert load_session().voice_id == "b"


def test_missing_voice_is_selected_once_it_appears(make_window: MakeWindow) -> None:
    save_session(voice_id="b")
    window = make_window(voices=("a", DEFAULT_VOICE))
    assert window._selected_voice_id() == DEFAULT_VOICE
    voices = [VoiceOption(name, name, "edge") for name in ("a", DEFAULT_VOICE, "b")]
    window.voice.controller = MagicMock(list_voices=lambda: voices)
    window.refresh_voices()
    assert window._selected_voice_id() == "b"
    window.close()


def test_voice_survives_a_failed_listing(make_window: MakeWindow) -> None:
    save_session(voice_id="b")
    window = make_window(voices=("a", DEFAULT_VOICE, "b"))
    working = window.voice.controller
    window.voice.controller = MagicMock(list_voices=MagicMock(side_effect=OSError))
    window.refresh_voices()
    assert window.voice.saved_choice() == ""
    window.voice.controller = working
    window.refresh_voices()
    assert window._selected_voice_id() == "b"
    window.close()


@pytest.mark.parametrize("choice", ["a", DEFAULT_VOICE])
def test_choosing_a_voice_replaces_the_missing_one(make_window: MakeWindow, choice: str) -> None:
    save_session(voice_id="b")
    window = make_window(voices=("a", DEFAULT_VOICE))
    assert window.select_voice(choice)
    window.close()
    assert load_session().voice_id == choice


def test_corrupt_settings_do_not_block_closing(make_window):
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    window = make_window()
    window.show()
    window.close()
    assert not window.isVisible()
    assert path.read_text(encoding="utf-8") == "{broken"
