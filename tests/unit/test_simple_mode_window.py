"""Simple-mode window smoke tests.

Skipped in CI when PyQt6 cannot import (module-level skip below).
Covers: window creates, the widget set is present (five core widgets
plus the recommendation line and the "Calibrate" button), voice list populated
with the curated set and the default selected, Start/Stop call the
controller, volume slider forwards to the controller, status bridge updates
the status line, the recommendation line reflects the scanner, the calibrate
button runs a calibration and updates the UI, close stops the controller.

Widgets are located by objectName (not by findChildren index) so added widgets
cannot shift the order the core-widget assertions rely on.
"""

from __future__ import annotations

import time
from typing import cast
from unittest.mock import MagicMock

import pytest

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (
        QApplication,
        QComboBox,
        QLabel,
        QLineEdit,
        QListWidget,
        QPushButton,
        QSlider,
    )
except ImportError as exc:  # pragma: no cover - CI without Qt libs
    pytest.skip(f"PyQt6 not usable: {exc}", allow_module_level=True)

from lindoma.core import audio_devices
from lindoma.core.runtime import CURATED_VOICES, DEFAULT_VOICE, SimpleModeController
from lindoma.core.voice_settings import VoiceTuning
from lindoma.hardware import scanner
from lindoma.ui.simple_mode import SimpleModeWindow


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


FAKE_OUTPUT_DEVICES = [
    audio_devices.OutputDevice(index=0, name="Speakers", is_default=True),
    audio_devices.OutputDevice(index=1, name="CABLE Input"),
]


@pytest.fixture
def window(app, monkeypatch):
    """A SimpleModeWindow with a MagicMock controller and fake audio devices."""
    monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
    monkeypatch.setattr(
        audio_devices, "list_output_devices", lambda *a, **k: list(FAKE_OUTPUT_DEVICES)
    )
    monkeypatch.setattr(audio_devices, "save_output_device", lambda name, path=None: None)
    controller = MagicMock()
    controller.running = False
    win = SimpleModeWindow(controller=controller)
    win._test_controller = controller  # type: ignore[attr-defined]
    yield win
    win.close()


def _widgets(win: SimpleModeWindow):
    """Locate every widget by objectName — order-independent."""
    central = win.centralWidget()
    assert central is not None
    return {
        "channel": central.findChild(QLineEdit, "channel"),
        "video_id": central.findChild(QLineEdit, "video_id"),
        "platform": central.findChild(QComboBox, "platform"),
        "voice_list": central.findChild(QListWidget, "voice_list"),
        "volume": central.findChild(QSlider, "volume"),
        "voice_volume": central.findChild(QSlider, "voice_volume"),
        "voice_speed": central.findChild(QSlider, "voice_speed"),
        "output_device": central.findChild(QComboBox, "output_device"),
        "device_label": central.findChild(QLabel, "device_label"),
        "start_stop": central.findChild(QPushButton, "start_stop"),
        "status": central.findChild(QLabel, "status"),
        "recommendation": central.findChild(QLabel, "recommendation"),
        "calibrate": central.findChild(QPushButton, "calibrate"),
    }


def _counts(win: SimpleModeWindow):
    central = win.centralWidget()
    return (
        len(central.findChildren(QLineEdit)),
        len(central.findChildren(QListWidget)),
        len(central.findChildren(QSlider)),
        len(central.findChildren(QComboBox)),
        len(central.findChildren(QPushButton)),
        len(central.findChildren(QLabel)),
    )


def _wait_for(predicate, app, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()


class _FakeCal:
    recommended_engine = "edge"
    reason = "тест"


class TestSimpleModeWindow:
    def test_window_creates(self, window):
        assert window.windowTitle() == "Lindoma — простой режим"
        assert window.isVisible() is False  # shown by the caller, not by __init__

    def test_widget_set_step8(self, window):
        w = _widgets(window)
        for name in (
            "channel",
            "video_id",
            "platform",
            "voice_list",
            "volume",
            "voice_volume",
            "voice_speed",
            "output_device",
            "device_label",
            "start_stop",
            "status",
            "recommendation",
            "calibrate",
        ):
            assert w[name] is not None, f"виджет {name} отсутствует"
        edits, lists, sliders, combos, buttons, labels = _counts(window)
        assert edits == 3, "поле канала + поле video_id + поиск голоса"
        assert lists == 1, "ровно один список голосов"
        assert sliders == 3, "мастер-громкость + per-voice громкость + per-voice скорость"
        assert combos == 4, "устройство вывода, платформа, фильтры движка и языка"
        assert buttons == 6, "Старт, калибровка, рекомендация, Twitch, каталог и сброс фильтров"
        assert labels >= 8
        assert all(
            w[k].accessibleName()
            for k in (
                "channel",
                "platform",
                "voice_list",
                "volume",
                "voice_volume",
                "voice_speed",
                "output_device",
            )
        )

    def test_calibrate_button_label(self, window):
        w = _widgets(window)
        assert w["calibrate"].text() == "Калибровать"

    def test_voice_list_populated_with_curated_set(self, window):
        voice_list = _widgets(window)["voice_list"]
        assert voice_list.count() == len(CURATED_VOICES)
        ids = [voice_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(voice_list.count())]
        assert ids == [option.id for option in CURATED_VOICES]

    def test_default_voice_selected(self, window):
        voice_list = _widgets(window)["voice_list"]
        current = voice_list.currentItem()
        assert current is not None
        assert current.data(Qt.ItemDataRole.UserRole) == DEFAULT_VOICE

    def test_start_button_calls_controller_start(self, window):
        controller = window._test_controller
        start = _widgets(window)["start_stop"]
        _widgets(window)["channel"].setText("testchan")
        start.click()
        controller.start.assert_called_once_with(
            "testchan", DEFAULT_VOICE, device=None, platform="twitch"
        )
        assert start.text() == "Стоп"

    def test_platform_switch_enables_video_id_field(self, window):
        w = _widgets(window)
        assert w["video_id"].isEnabled() is False  # Twitch by default
        w["platform"].setCurrentIndex(1)  # YouTube
        QApplication.processEvents()
        assert w["video_id"].isEnabled() is True
        assert w["channel"].isEnabled() is False

    def test_start_youtube_passes_video_id(self, window):
        controller = window._test_controller
        w = _widgets(window)
        w["platform"].setCurrentIndex(1)  # YouTube
        w["video_id"].setText("jfKfPfyJRdk")
        w["start_stop"].click()
        controller.start.assert_called_once_with(
            "jfKfPfyJRdk", DEFAULT_VOICE, device=None, platform="youtube"
        )

    def test_output_device_dropdown_defaults_to_system_default(
        self, window: SimpleModeWindow
    ) -> None:
        combo = _widgets(window)["output_device"]
        assert combo.count() >= 2, "System default + минимум одно фейковое устройство"
        assert window._device_combo.itemText(0) == "Системное устройство"
        assert combo.currentData() is None, "по умолчанию — System default"

    def test_start_passes_selected_device(self, window):
        controller = window._test_controller
        combo = _widgets(window)["output_device"]
        combo.setCurrentIndex(2)
        assert combo.currentData() == "CABLE Input"
        _widgets(window)["channel"].setText("testchan")
        _widgets(window)["start_stop"].click()
        controller.start.assert_called_once_with(
            "testchan", DEFAULT_VOICE, device="CABLE Input", platform="twitch"
        )

    def test_device_selection_persisted_on_start(self, window, monkeypatch):
        saved: list[str] = []
        monkeypatch.setattr(
            audio_devices, "save_output_device", lambda name, path=None: saved.append(name)
        )
        combo = _widgets(window)["output_device"]
        combo.setCurrentIndex(2)  # CABLE Input
        _widgets(window)["channel"].setText("testchan")
        _widgets(window)["start_stop"].click()
        assert saved == ["CABLE Input"], "выбор устройства сохранён при старте"

    def test_device_combo_disabled_while_running(self, window):
        combo = _widgets(window)["output_device"]
        _widgets(window)["channel"].setText("testchan")
        _widgets(window)["start_stop"].click()
        assert combo.isEnabled() is False, "dropdown блокируется во время воспроизведения"
        _widgets(window)["start_stop"].click()
        assert combo.isEnabled() is True, "dropdown разблокируется после стопа"

    def test_stop_button_calls_controller_stop(self, window):
        controller = window._test_controller
        start = _widgets(window)["start_stop"]
        _widgets(window)["channel"].setText("testchan")
        start.click()
        controller.start.assert_called_once()
        start.click()
        controller.stop.assert_called_once_with(timeout=0)
        assert start.text() == "Старт"

    def test_volume_slider_forwards_to_controller(self, window):
        controller = window._test_controller
        slider = _widgets(window)["volume"]
        slider.setValue(50)
        controller.set_volume.assert_called_with(0.5)
        slider.setValue(0)
        controller.set_volume.assert_called_with(0.0)

    def test_status_bridge_updates_status_line(self, window, app):
        status_label = _widgets(window)["status"]
        window._bridge.status.emit("Подключено: #testchan", "info")
        app.processEvents()
        assert status_label.text() == "Подключено: #testchan"
        window._bridge.status.emit("Сеть недоступна", "error")
        app.processEvents()
        assert status_label.text() == "Сеть недоступна"
        assert status_label.property("role") == "error"

    def test_recommendation_line_reflects_scanner(self, app, monkeypatch):
        monkeypatch.setattr(scanner, "current_recommendation", lambda: ("edge", "тест-причина"))
        controller = MagicMock()
        controller.running = False
        win = SimpleModeWindow(controller=controller)
        try:
            rec = _widgets(win)["recommendation"]
            assert rec.text() == "рекомендовано: edge (тест-причина)"
        finally:
            win.close()

    def test_calibrate_done_updates_ui(self, window: SimpleModeWindow) -> None:
        w = _widgets(window)
        window.calibration.show_result("edge", "тест")
        assert w["recommendation"].text() == "рекомендовано: edge (тест)"
        assert w["status"].text() == "Калибровка завершена: edge — тест"
        assert w["calibrate"].isEnabled() is True

    def test_calibrate_button_runs_calibration_and_updates_ui(self, window, app, monkeypatch):
        calls = []

        def fake_calibrate(*args, **kwargs):
            calls.append(1)
            return _FakeCal()

        monkeypatch.setattr(scanner, "calibrate", fake_calibrate)
        calibrate = _widgets(window)["calibrate"]
        calibrate.click()
        assert calibrate.isEnabled() is False
        assert _wait_for(lambda: len(calls) == 1, app), "calibrate() не вызван"
        assert _wait_for(
            lambda: _widgets(window)["recommendation"].text() == "рекомендовано: edge (тест)",
            app,
        ), "строка рекомендации не обновилась"
        assert calibrate.isEnabled() is True

    def test_close_event_stops_controller(self, window):
        controller = window._test_controller
        start = _widgets(window)["start_stop"]
        _widgets(window)["channel"].setText("testchan")
        start.click()  # start
        controller.stop.reset_mock()
        window.close()
        controller.stop.assert_called_once_with(timeout=0)

    def test_voice_tuning_sliders_have_expected_ranges(self, window):
        w = _widgets(window)
        assert w["voice_volume"].minimum() == 0
        assert w["voice_volume"].maximum() == 100
        assert w["voice_speed"].minimum() == 50
        assert w["voice_speed"].maximum() == 200

    def test_voice_sliders_forward_to_controller(self, window):
        controller = window._test_controller
        w = _widgets(window)
        # Speed first: the last set_voice_tuning call must carry both values.
        w["voice_speed"].setValue(150)  # speed = 1.5
        w["voice_volume"].setValue(70)  # volume = 0.7
        controller.set_voice_tuning.assert_called_with(DEFAULT_VOICE, 0.7, 1.5)

    def test_voice_selection_loads_tuning_into_sliders(self, window):
        controller = window._test_controller
        controller.voice_tuning.return_value = VoiceTuning(volume=0.4, speed=1.5)
        w = _widgets(window)
        w["voice_list"].setCurrentRow(1)
        QApplication.processEvents()
        assert w["voice_volume"].value() == 40
        assert w["voice_speed"].value() == 150


def test_delayed_stop_keeps_start_disabled_until_worker_releases_device(window, app):
    controller = window._test_controller
    button = _widgets(window)["start_stop"]
    _widgets(window)["channel"].setText("example")
    button.click()
    controller.running = True
    button.click()
    assert not button.isEnabled()
    assert not _widgets(window)["platform"].isEnabled()
    button.click()
    controller.start.assert_called_once()
    controller.running = False
    assert _wait_for(lambda: button.isEnabled() and button.text() == "Старт", app)


@pytest.fixture
def curated_voices(monkeypatch: pytest.MonkeyPatch) -> None:
    """List only the built-in voices, without asking the engines."""
    monkeypatch.setattr(
        SimpleModeController, "list_voices", MagicMock(return_value=list(CURATED_VOICES))
    )


@pytest.mark.usefixtures("curated_voices")
def test_youtube_desktop_start_play_stop_with_mocked_io(app, monkeypatch):
    """Actual window, controller and WAV playback path; no account or sound device."""
    import asyncio
    import io
    import sys
    import threading
    import wave
    from types import SimpleNamespace

    from lindoma.core import runtime
    from lindoma.ui.queue_panel import QueuePanel

    selected = []
    connected = threading.Event()
    entered = threading.Event()
    release = threading.Event()
    aborted = threading.Event()

    class Listener:
        def set_event_listener(self, listener):
            self.events = listener

        async def connect(self, channel):
            selected.append(channel)
            connected.set()

        async def wait_disconnected(self):
            await asyncio.Event().wait()

        async def disconnect(self):
            pass

    listener = Listener()

    def create_listener(platform):
        selected.append(platform)
        assert threading.current_thread() is not threading.main_thread()
        return listener

    def speak(text, voice, **kwargs):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            w.writeframes(bytes(16000))
        return buf.getvalue()

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def write(self, block):
            entered.set()
            assert release.wait(5)

        def abort(self):
            aborted.set()

    monkeypatch.setattr(runtime, "build_listener", create_listener)
    monkeypatch.setattr(runtime, "_default_engine", lambda name: SimpleNamespace(speak=speak))
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda *a, **k: [])
    monkeypatch.setattr(audio_devices, "load_output_device", lambda *a, **k: "")
    monkeypatch.setattr(audio_devices, "save_output_device", lambda *a, **k: None)
    monkeypatch.setitem(
        sys.modules, "sounddevice", SimpleNamespace(OutputStream=lambda **kw: Stream())
    )
    win = SimpleModeWindow()
    panel = QueuePanel(None)
    try:
        panel.set_controller(win.controller)
        w = _widgets(win)
        w["platform"].setCurrentIndex(1)
        win._video_id_edit.setText("test_video1")
        w["start_stop"].click()
        assert _wait_for(connected.is_set, app)
        assert selected == ["youtube", "test_video1"]
        listener.events.on_message(SimpleNamespace(user="viewer", message="hello"))
        assert _wait_for(entered.is_set, app)
        panel._sync_from_controller()
        assert panel._current_index == 0
        assert win.controller.pending_messages[0].platform == "youtube"
        panel.volume_slider.setValue(39)
        assert win.controller.volume == 0.39
        w["start_stop"].click()
        assert not w["start_stop"].isEnabled()
        release.set()
        assert _wait_for(lambda: aborted.is_set() and not win.controller.running, app)
        assert _wait_for(lambda: w["start_stop"].isEnabled(), app)
        panel._sync_from_controller()
        assert not panel._messages
        assert win.controller.played == 0
    finally:
        release.set()
        win.controller.stop()
        panel.close()
        win.close()


def test_missing_device_is_not_lost(app, monkeypatch):
    saves = []
    monkeypatch.setattr(audio_devices, "load_output_device", lambda: "USB headset")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: list(FAKE_OUTPUT_DEVICES))
    monkeypatch.setattr(audio_devices, "save_output_device", saves.append)
    ctl = MagicMock()
    ctl.running = False
    win = SimpleModeWindow(controller=ctl)
    win._channel_edit.setText("test")
    assert win._selected_device() == "USB headset"
    assert not win._start_button.isEnabled() and not saves
    win._device_combo.setCurrentIndex(0)
    win._start_button.click()
    assert saves == [""]
    win.close()


def test_unavailable_voice_reports_failure_and_retains_selection(window):
    previous = window._selected_voice_id()
    assert window.select_voice("unknown-voice") is False
    assert window._selected_voice_id() == previous
    assert "недоступен" in window._status_label.text()


def test_recommendation_is_explicit_opt_in(window: SimpleModeWindow) -> None:
    previous = window._selected_voice_id()
    window.calibration.show_result("edge", "Измерено")
    assert window._selected_voice_id() == previous
    window._apply_rec.click()
    assert window._selected_voice_id() == "ru-RU-SvetlanaNeural"


def test_temporary_default_does_not_overwrite_preferred_device(app, monkeypatch):
    saves = []
    monkeypatch.setattr(audio_devices, "load_output_device", lambda: "USB headset")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: list(FAKE_OUTPUT_DEVICES))
    monkeypatch.setattr(audio_devices, "save_output_device", saves.append)
    ctl = MagicMock()
    ctl.running = False
    win = SimpleModeWindow(controller=ctl)
    win._channel_edit.setText("test")
    win._device_combo.setCurrentIndex(win.audio.temporary_row)
    win._start_button.click()
    assert ctl.start.call_args.kwargs["device"] is None
    assert not saves
    win.close()


def test_failed_tuning_save_restores_persisted_value(window: SimpleModeWindow) -> None:
    ctrl = MagicMock()
    ctrl.voice_tuning.return_value = VoiceTuning(volume=0.25, speed=1.0)
    window.voice.controller = ctrl
    window.voice.load_tuning()
    ctrl.set_voice_tuning.side_effect = OSError("read-only")
    window._voice_volume_slider.setValue(73)
    assert window._voice_volume_slider.value() == 25
    assert "не сохранены" in window._status_label.text()


def test_warning_stays_until_it_is_removed(window: SimpleModeWindow) -> None:
    window._on_status("нет эффекта", "warning")
    window._on_status("▶ user: привет", "playing")
    assert window.warning.text() == "нет эффекта"
    assert not window.warning.isHidden()
    assert window._status_label.text() == "▶ user: привет"
    window._on_status("", "warning")
    assert window.warning.isHidden()


def test_offline_start_does_not_call_controller(window: SimpleModeWindow) -> None:
    from lindoma.user_paths import current

    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"privacy":{"offline":true}}', encoding="utf-8")
    window._channel_edit.setText("synthetic")
    window._start_button.click()
    cast("MagicMock", window._controller).start.assert_not_called()
