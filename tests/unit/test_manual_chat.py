"""Offscreen desktop entry point for typed speech; no physical/network output."""
import io
import threading
import time
import wave
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication

from lindoma.ui.manual_chat import MAX_HISTORY, MAX_TEXT, ManualChat
from lindoma.ui.main_window import MainWindow


def _wait(app, predicate, timeout=4):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.005)
    assert predicate()


def _voice(key, engine, installed):
    return SimpleNamespace(id=key, source=engine, name=key, is_local=installed, language="ru")


def _wav():
    handle = io.BytesIO()
    with wave.open(handle, "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x00" * 100)
    return handle.getvalue()


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    from lindoma.core import audio_devices, runtime

    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: [
        audio_devices.OutputDevice(3, "QA-only (no playback)")])
    app = QApplication.instance() or QApplication([])
    reg = MagicMock()
    reg.languages = []
    reg.available_sources = []
    reg.filter_voices.return_value = []
    reg.get_all_voices.return_value = [
        _voice("my_local_voice", "piper", True), _voice("cold", "kokoro", False),
        _voice("cloud", "edge", False)]
    reg._get_engine.return_value.speak.return_value = _wav()
    played = []
    monkeypatch.setattr(runtime, "play_wav", lambda data, **kw: played.append((data, kw)))
    window = MainWindow(reg, settings_path=tmp_path / "settings.json")
    window.show()
    chat = window.manual_chat
    chat.output.set_gain(0.8)
    chat.output.set_device(None)
    window.tabs.setCurrentWidget(chat)
    _wait(app, lambda: chat.voice.count() == 3)
    reg._get_engine.reset_mock()  # count only typed speech, not initial local availability scans
    yield app, window, chat, reg, played
    chat.stop()
    _wait(app, lambda: not chat.output.busy)
    chat.output.set_streaming(False)
    window.close()
    window.deleteLater()
    app.processEvents()


def test_manual_main_tab_routes_selected_voice_and_never_joins_platform(desktop):
    app, window, chat, reg, played = desktop
    assert window.tabs.tabText(window.tabs.currentIndex()) == "Тестовый чат"
    assert not window._simple_window.controller.running
    chat.speed.setValue(1.3)
    chat.volume_slider.setValue(0)
    assert chat.volume.value() == 0
    chat.volume_slider.setValue(3750)
    assert chat.volume.value() == 37.5
    chat.volume.setValue(0.01)
    assert chat.volume_slider.value() == 1
    chat.device.setCurrentIndex(1)
    phrase = '<img src="local"> & <hello>'
    chat.input.setText(phrase)
    chat.input.returnPressed.emit()
    _wait(app, lambda: chat.status.text() == "Фраза озвучена.")
    reg._get_engine.assert_called_once_with("piper")
    reg._get_engine.return_value.speak.assert_called_once_with(phrase, "my_local_voice", speed=1.3)
    assert len(played) == 1
    _, kw = played[0]
    assert kw["device"] == 3 and kw["strict_device"]
    assert kw["live_volume"]() == pytest.approx(0.8 * 0.0001)
    assert chat.history.toPlainText().endswith(phrase)
    chat.clear.click()
    assert not chat.history.toPlainText() and not window._simple_window.controller.running


def test_manual_unknown_never_substitutes_and_cold_never_downloads(desktop):
    app, _, chat, reg, played = desktop
    chat.input.setText("Тест")
    chat.select_voice("cold")
    assert not chat.send.isEnabled() and "не установлен" in chat.voice_hint.text()
    chat.input.returnPressed.emit()
    chat.select_voice("missing")
    _wait(app, lambda: not chat._scanning)
    assert chat.voice.currentIndex() == -1 and not chat.send.isEnabled()
    assert "недоступен" in chat.voice_hint.text()
    reg._get_engine.assert_not_called()
    assert not played


def test_cloud_requires_consent_and_no_fallback_on_failure(desktop):
    app, _, chat, reg, played = desktop
    chat.select_voice("cloud")
    chat.input.setText("private")
    assert not chat.send.isEnabled()
    chat.cloud_ok.setChecked(True)
    reg._get_engine.return_value.speak.side_effect = RuntimeError("private")
    chat.send.click()
    _wait(app, lambda: not chat.output.busy)
    assert "private" not in chat.status.text() and "не удался" in chat.status.text()
    reg._get_engine.assert_called_once_with("edge")
    assert not played


def test_tab_leave_discards_slow_synthesis_without_overlap(desktop):
    app, window, chat, reg, played = desktop
    started, release = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        started.set()
        release.wait(2)
        return _wav()

    reg._get_engine.return_value.speak.side_effect = slow
    chat.input.setText("Дождаться")
    chat.send.click()
    assert started.wait(1)
    try:
        assert chat.output.begin(object()) is None
        window.tabs.setCurrentIndex(0)
        assert chat.job.cancel_event.is_set()
    finally:
        release.set()
    _wait(app, lambda: not chat.output.busy)
    assert not played and chat.status.text() == "Остановлено."


def test_busy_live_and_input_bounds(desktop):
    _, _, chat, reg, _ = desktop
    chat.input.setText("x" * (MAX_TEXT + 50))
    assert len(chat.input.text()) == MAX_TEXT + 50  # draft preserved, over budget
    assert not chat.send.isEnabled()
    chat.input.setText("x" * MAX_TEXT)
    for i in range(MAX_HISTORY + 10):
        chat.history.appendPlainText(str(i))
    assert chat.history.document().blockCount() == MAX_HISTORY
    chat.output.set_streaming(True)
    assert not chat.send.isEnabled() and "трансляции" in chat.status.text()
    chat.input.returnPressed.emit()
    reg._get_engine.assert_not_called()
    chat.output.set_streaming(False)
    assert chat.send.isEnabled()


def test_missing_device_is_not_rerouted(desktop, monkeypatch):
    from lindoma.core import audio_devices
    app, _, chat, _, played = desktop
    chat.device.setCurrentIndex(1)
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: [])
    chat.input.setText("Проверка")
    chat.send.click()
    _wait(app, lambda: not chat.output.busy)
    assert not played and "аудиовыход недоступен" in chat.status.text()


def test_stop_interrupts_active_playback(desktop, monkeypatch):
    from lindoma.core import runtime
    app, _, chat, _, _ = desktop
    active, interrupted = threading.Event(), threading.Event()

    def audio_sink(_data, **kw):
        active.set()
        if kw["cancel"].wait(2):
            interrupted.set()

    monkeypatch.setattr(runtime, "play_wav", audio_sink)
    chat.input.setText("Остановить")
    chat.send.click()
    assert active.wait(1)
    chat.stop_button.click()
    _wait(app, lambda: not chat.output.busy)
    assert interrupted.is_set() and chat.status.text() == "Остановлено."


def test_stop_on_audio_handoff_does_not_record_unplayed_phrase(
    desktop: tuple[
        QApplication, MainWindow, ManualChat, MagicMock,
        list[tuple[bytes, dict[str, object]]],
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _, chat, _, played = desktop
    entered, resume = threading.Event(), threading.Event()
    original = chat.output.play

    def gated_play(
        audio: bytes, cancel: threading.Event, *, gain_scale: float,
        device_name: str | None, on_first_write: Callable[[], None],
    ) -> None:
        entered.set()
        assert resume.wait(3)
        original(
            audio, cancel, gain_scale=gain_scale, device_name=device_name,
            on_first_write=on_first_write,
        )

    monkeypatch.setattr(chat.output, "play", gated_play)
    chat.input.setText("Проверка")
    chat.send.click()
    try:
        assert entered.wait(2)
        chat.stop_button.click()
    finally:
        resume.set()
    _wait(app, lambda: not chat.output.busy)
    assert not played
    assert not chat.history.toPlainText()
    assert chat.input.text() == "Проверка"
    assert chat.status.text() == "Остановлено."


def test_import_signal_refreshes_voice_and_selects_exact_id(desktop):
    app, window, chat, reg, _ = desktop
    new_id = "piper_custom_007"
    imported = _voice(new_id, "piper", True)
    reg.get_all_voices.return_value = [*reg.get_all_voices.return_value, imported]
    window._on_catalog_voice_installed(new_id)
    window._on_catalog_voice_selected(new_id)
    _wait(app, lambda: not chat._scanning and chat.voice.currentData() == new_id)
    chat.input.setText("Моя модель")
    chat.send.click()
    _wait(app, lambda: not chat.output.busy)
    reg._get_engine.return_value.speak.assert_called_once_with("Моя модель", new_id, speed=1.0)


def test_audio_processor_receives_test_scope_before_gain(desktop, monkeypatch):
    from lindoma.ui import manual_chat
    app, _, chat, reg, played = desktop
    processor = MagicMock(return_value=b"converted")
    monkeypatch.setattr(manual_chat, "process_audio", processor)
    chat.input.setText("Проверка")
    chat.send.click()
    _wait(app, lambda: not chat.output.busy)
    assert processor.call_args.args == (_wav(),)
    assert processor.call_args.kwargs["scope"] == "test"
    assert played[0][0] == b"converted"
    reg._get_engine.assert_called_once_with("piper")


def test_stop_during_plugin_discards_late_result(desktop, monkeypatch):
    from lindoma.ui import manual_chat
    app, _, chat, _, played = desktop
    started = threading.Event()

    def convert(wav, *, scope, cancel, on_fallback):
        started.set()
        cancel.wait(2)
        return b"late"

    monkeypatch.setattr(manual_chat, "process_audio", convert)
    chat.input.setText("Проверка")
    chat.send.click()
    assert started.wait(1)
    chat.stop()
    _wait(app, lambda: not chat.output.busy)
    assert not played and chat.status.text() == "Остановлено."


def test_installed_silero_preparation_does_not_play_or_use_user_text(desktop):
    from lindoma.tts.silero_engine import SILERO_VOICE_IDS
    app, window, chat, reg, played = desktop
    vid = SILERO_VOICE_IDS[0]
    entered, finish = threading.Event(), threading.Event()
    def prepare(voice, *, cancel_event):
        assert voice == vid
        entered.set()
        return finish.wait(3) and not cancel_event.is_set()
    engine = reg._get_engine.return_value
    engine.prepare.side_effect = prepare
    reg.get_all_voices.return_value = [_voice(vid, "silero", True)]
    chat.select_voice(vid)
    _wait(app, entered.is_set)
    chat.input.setText("test")
    assert chat.input.isEnabled() and not chat.send.isEnabled() and not played
    engine.speak.assert_not_called()
    finish.set()
    _wait(app, lambda: chat.send.isEnabled())
    assert chat.input.text() == "test" and not played
    engine.prepare.assert_called_once()


def test_leaving_chat_cooperatively_cancels_warmup(desktop):
    from lindoma.tts.silero_engine import SILERO_VOICE_IDS
    app, window, chat, reg, played = desktop
    vid = SILERO_VOICE_IDS[0]
    entered, cancelled = threading.Event(), threading.Event()
    def prepare(voice, *, cancel_event):
        entered.set()
        if cancel_event.wait(3):
            cancelled.set()
        return False
    engine = reg._get_engine.return_value
    engine.prepare.side_effect = prepare
    reg.get_all_voices.return_value = [_voice(vid, "silero", True)]
    chat.select_voice(vid)
    _wait(app, entered.is_set)
    window.tabs.setCurrentIndex(0)
    _wait(app, lambda: cancelled.is_set() and not chat.output.busy)
    engine.cancel.assert_not_called()
    assert not played
