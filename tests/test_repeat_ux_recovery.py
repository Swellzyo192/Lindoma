"""Form validation and retry after a transient local catalog error; no network/audio."""
from types import SimpleNamespace
import time
from unittest.mock import Mock, patch

import pytest

QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
from lindoma.ui import i18n


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("platform,invalid,valid,normalized", [
    ("youtube", "bad", "https://youtu.be/abcdefghijk", "abcdefghijk"),
    ("twitch", "bad input", "https://www.twitch.tv/TestRoom", "testroom"),
])
def test_stream_target_guidance_tracks_validation(monkeypatch, tmp_path, language, platform, invalid, valid, normalized):
    from lindoma.ui.simple_mode import SimpleModeWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(i18n, "_active", language)
    controller = Mock(running=False)
    controller.voice_tuning.return_value = SimpleNamespace(volume=1, speed=1)
    with patch("lindoma.core.env.resolve_twitch_env", return_value=SimpleNamespace(
        source="primary", token="test-token", client_id="test-app", env={}
    )), patch("lindoma.core.audio_devices.list_output_devices", return_value=[]), \
         patch.object(SimpleModeWindow, "_warm_selection"), patch.object(SimpleModeWindow, "_refresh_recommendation"):
        win = SimpleModeWindow(controller, settings_path=tmp_path / "settings.json")
        try:
            win.show()
            win._platform_combo.setCurrentIndex(win._platform_combo.findData(platform))
            target = win._video_id_edit if platform == "youtube" else win._channel_edit
            target.setText(invalid)
            assert not win._start_button.isEnabled()
            reason = win._status_label.text()
            assert reason == win._start_button.toolTip()
            win._start_button.click()
            controller.start.assert_not_called()
            # Even a direct invocation keeps its own validation (then recovers).
            win._on_start_stop()
            assert win._status_label.property("role") == "error"
            target.setText(valid)
            assert win._start_button.isEnabled()
            assert win._status_label.text() != reason
            assert win._status_label.property("role") != "error"
            # Editing input must not erase a separate session failure.
            win._on_status("session failed", "error")
            target.setText(invalid)
            assert win._status_label.text() == "session failed"
            target.setText(valid)
            win._start_button.click()
            assert controller.start.call_args.args[0] == normalized
        finally:
            win.close()
            app.processEvents()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_failed_manual_scan_retains_selection_and_draft_without_allowing_speech(language, monkeypatch):
    from lindoma.ui.manual_chat import ManualChat
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(i18n, "_active", language)
    voice = SimpleNamespace(id="piper_local", name="Local", source="piper", language="ru", is_local=True)
    registry = Mock()
    registry.get_all_voices.side_effect = [(voice,), OSError("private name"), (voice,), ()]

    def wait_scan():
        end = time.monotonic() + 2
        while chat._scanning and time.monotonic() < end:
            app.processEvents()
            time.sleep(.002)
        assert not chat._scanning

    with patch("lindoma.core.audio_devices.list_output_devices", return_value=[]), \
         patch("lindoma.core.audio_devices.load_output_device", return_value=None):
        chat = ManualChat(registry)
        chat.show()
        try:
            chat.activate(True)
            wait_scan()
            chat.input.setText("draft")
            assert chat.send.isEnabled() and not chat.retry_scan.isVisible()
            chat.activate(False)
            chat.activate(True)
            wait_scan()
            assert chat.voice.currentData() == voice.id and chat.input.text() == "draft"
            assert chat.retry_scan.isVisible() and chat.retry_scan.isEnabled()
            assert "private" not in chat.status.text()
            assert not chat.send.isEnabled()
            chat.speak()
            registry._get_engine.assert_not_called()
            chat.retry_scan.click()
            wait_scan()
            assert chat.send.isEnabled() and not chat.retry_scan.isVisible()
            assert chat.voice.currentData() == voice.id and chat.input.text() == "draft"
            # A *successful*, actually empty registry must not retain stale voices.
            chat.refresh()
            wait_scan()
            assert chat.voice.count() == 0 and not chat.retry_scan.isVisible()
            assert not chat.send.isEnabled()
        finally:
            chat.close()
