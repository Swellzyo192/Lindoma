"""Simple-mode window smoke tests (step 6, extended in step 8).

Skipped in CI when PyQt6 cannot import (module-level skip below).
Covers: window creates, the step-8 widget set is present (five core widgets
plus the recommendation line and the "Calibrate" button), voice list populated
with the curated set and the default selected, Start/Stop call the
controller, volume slider forwards to the controller, status bridge updates
the status line, the recommendation line reflects the scanner, the calibrate
button runs a calibration and updates the UI, close stops the controller.

Widgets are located by objectName (not by findChildren index) so the step-8
additions cannot shift the order the core-widget assertions rely on.
"""

from __future__ import annotations

import time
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

from lindoma.core import audio_devices  # noqa: E402
from lindoma.core.runtime import CURATED_VOICES, DEFAULT_VOICE  # noqa: E402
from lindoma.core.voice_settings import VoiceTuning  # noqa: E402
from lindoma.hardware import scanner  # noqa: E402
from lindoma.ui.simple_mode import SimpleModeWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


FAKE_OUTPUT_DEVICES = [
    audio_devices.OutputDevice(index=0, name="Speakers", is_default=True),
    audio_devices.OutputDevice(index=1, name="CABLE Input"),
]


@pytest.fixture(autouse=True)
def synthetic_account(monkeypatch):
    from lindoma.core import env
    monkeypatch.setattr(env, "resolve_twitch_env", lambda: env.ResolveResult("primary", None, "test-app", "test-token", (), {}))

@pytest.fixture()
def window(app, monkeypatch):
    """A SimpleModeWindow with a MagicMock controller and fake audio devices."""
    monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
    monkeypatch.setattr(
        audio_devices, "list_output_devices", lambda *a, **k: list(FAKE_OUTPUT_DEVICES)
    )
    monkeypatch.setattr(
        audio_devices, "save_output_device", lambda name, path=None: None
    )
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
        assert edits >= 3, "канал, video_id и поиск голоса"
        assert lists == 1, "ровно один список голосов"
        assert sliders == 3, "мастер-громкость + per-voice громкость + per-voice скорость"
        assert combos >= 2, "вывод и платформа плюс фильтры библиотеки"
        assert buttons >= 7, "Core controls plus account management and tuning"
        assert labels >= 8  # Every adjustable control now has a visible label.
        assert all(w[k].accessibleName() for k in ("channel", "platform", "voice_list", "volume", "voice_volume", "voice_speed", "output_device"))

    def test_calibrate_button_label(self, window):
        w = _widgets(window)
        assert w["calibrate"].text() == "Калибровать"

    def test_voice_list_populated_with_curated_set(self, window):
        voice_list = _widgets(window)["voice_list"]
        assert voice_list.count() == len(CURATED_VOICES)
        ids = [voice_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(voice_list.count())]
        assert sorted(ids) == sorted(option.id for option in CURATED_VOICES)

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
        controller.start.assert_called_once_with("testchan", DEFAULT_VOICE, device=None, platform="twitch")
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
        controller.start.assert_called_once_with("jfKfPfyJRdk", DEFAULT_VOICE, device=None, platform="youtube")

    def test_youtube_rejects_bad_link_before_start_and_allows_correction(self, window):
        w = _widgets(window)
        w["platform"].setCurrentIndex(1)
        w["video_id"].setText("https://example.org/watch?v=abcdefghijk")
        w["start_stop"].click()
        window._test_controller.start.assert_not_called()
        assert "11" in w["status"].text()
        w["video_id"].setText("https://www.youtube.com/live/abcde_fg-12?feature=share")
        w["start_stop"].click()
        window._test_controller.start.assert_called_once_with("abcde_fg-12", DEFAULT_VOICE, device=None, platform="youtube")

    def test_disabled_start_explains_empty_youtube_field(self, window):
        w = _widgets(window)
        w["platform"].setCurrentIndex(1)
        assert not w["start_stop"].isEnabled()
        assert "YouTube" in w["start_stop"].toolTip()
        assert w["start_stop"].accessibleDescription() == w["start_stop"].toolTip()
        assert w["status"].text() == w["start_stop"].toolTip()
        w["video_id"].setText("abcde_fg-12")
        assert w["start_stop"].isEnabled() and w["status"].text() == "Можно начинать озвучку."
        # Changing a prerequisite must not overwrite an ongoing error report.
        window._on_status("Проверьте подключение", "error")
        w["video_id"].clear()
        assert w["status"].text() == "Проверьте подключение"

    def test_output_device_dropdown_defaults_to_system_default(self, window):
        combo = _widgets(window)["output_device"]
        assert combo.count() >= 2, "System default + минимум одно фейковое устройство"
        assert combo.itemText(0) == "Системное устройство по умолчанию"
        assert combo.currentData() is None, "по умолчанию — System default"

    def test_start_passes_selected_device(self, window):
        controller = window._test_controller
        combo = _widgets(window)["output_device"]
        # index 0 = System default, 1 = Speakers, 2 = CABLE Input (fake list)
        combo.setCurrentIndex(2)
        assert combo.currentData() == "CABLE Input"
        _widgets(window)["channel"].setText("testchan")
        _widgets(window)["start_stop"].click()
        controller.start.assert_called_once_with(
            "testchan", DEFAULT_VOICE, device="CABLE Input", platform="twitch"
        )

    def test_device_selection_persisted_on_start(self, window):
        from lindoma.core.session_settings import load_session
        from lindoma.user_paths import current
        path = current().settings_file
        combo = _widgets(window)["output_device"]
        combo.setCurrentIndex(2)  # CABLE Input
        _widgets(window)["channel"].setText("testchan")
        _widgets(window)["start_stop"].click()
        saved = load_session(path)
        assert saved.output_device == "CABLE Input", "выбор устройства сохранён при старте"
        assert saved.channel == "testchan"
        assert saved.voice_id == DEFAULT_VOICE
        assert saved.platform == "twitch"
        assert saved.master_volume == window._volume_slider.value()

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
        # First click starts, second stops.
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

    def test_calibrate_done_updates_ui(self, window):
        w = _widgets(window)
        window._on_calibrate_done(
            "рекомендовано: edge (тест)", "Калибровка завершена: edge — тест", "stopped"
        )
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
        # Button disables immediately while the background thread runs.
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

    # -- per-voice tuning (slice 1) --

    def test_voice_tuning_sliders_have_expected_ranges(self, window):
        w = _widgets(window)
        assert w["voice_volume"].minimum() == 0
        assert w["voice_volume"].maximum() == 100
        assert w["voice_speed"].minimum() == 50
        assert w["voice_speed"].maximum() == 200

    def test_voice_sliders_forward_to_controller(self, window):
        controller = window._test_controller
        w = _widgets(window)
        # Speed first, then volume: the final set_voice_tuning call must carry
        # both slider values for the currently selected voice.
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
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=lambda **kw: Stream()))
    win = SimpleModeWindow()
    panel = QueuePanel(None)
    try:
        panel.set_controller(win.controller)
        w = _widgets(win)
        w["platform"].setCurrentIndex(1)
        w["video_id"].setText("test-video1")
        w["start_stop"].click()
        assert _wait_for(connected.is_set, app)
        assert selected == ["youtube", "test-video1"]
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

def test_missing_device_is_not_lost(app, monkeypatch, tmp_path):
    from lindoma.core.session_settings import load_session, save_session
    path = tmp_path / "settings.json"
    save_session(path, output_device="USB headset")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: list(FAKE_OUTPUT_DEVICES))
    ctl = MagicMock()
    ctl.running = False
    win = SimpleModeWindow(controller=ctl, settings_path=path)
    win._channel_edit.setText("test")
    assert win._selected_device() == "USB headset"
    assert not win._start_button.isEnabled()
    assert load_session(path).output_device == "USB headset"
    win._device_combo.setCurrentIndex(0)
    win._start_button.click()
    ctl.start.assert_called_once_with("test", DEFAULT_VOICE, device=None, platform="twitch")
    assert load_session(path).output_device == ""
    win.close()
    assert load_session(path).output_device == ""


def test_unavailable_voice_reports_failure_and_retains_selection(window):
    previous = window._selected_voice_id()
    assert window.select_voice("unknown-voice") is False
    assert window._selected_voice_id() == previous
    assert "недоступен" in window._status_label.text()


def test_recommendation_is_explicit_opt_in(window):
    previous = window._selected_voice_id()
    window._on_calibrate_done("Edge", "Измерено", "stopped", "edge")
    assert window._selected_voice_id() == previous
    window._apply_rec.click()
    assert window._selected_voice_id() == "ru-RU-SvetlanaNeural"


def test_temporary_default_does_not_overwrite_preferred_device(app, monkeypatch, tmp_path):
    from lindoma.core.session_settings import load_session, save_session
    path = tmp_path / "settings.json"
    save_session(path, output_device="USB headset")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: list(FAKE_OUTPUT_DEVICES))
    ctl = MagicMock()
    ctl.running = False
    win = SimpleModeWindow(controller=ctl, settings_path=path)
    win._channel_edit.setText("test")
    win._device_combo.setCurrentIndex(win._temporary_device_row)
    win._start_button.click()
    assert ctl.start.call_args.kwargs["device"] is None
    assert load_session(path).output_device == "USB headset"
    assert load_session(path).channel == "test"
    win.close()
    assert load_session(path).output_device == "USB headset"


def test_failed_tuning_save_restores_persisted_value(window):
    ctrl = window.controller
    ctrl.voice_tuning.return_value = VoiceTuning(volume=0.25, speed=1.0)
    window._load_voice_tuning(window._selected_voice_id())
    ctrl.set_voice_tuning.side_effect = OSError("read-only")
    window._voice_volume_slider.setValue(73)
    assert window._voice_volume_slider.value() == 25
    assert "не сохранены" in window._status_label.text()


def test_late_voice_snapshot_does_not_render_after_close_or_reopen(window, app):
    from unittest.mock import patch
    epoch = window._voice_scan_epoch
    old_options = list(CURATED_VOICES)
    with patch.object(window, "_render_voice_options") as render:
        window._voiceSnapshot.emit(epoch, old_options)  # real queued Qt connection
        window.close()
        app.processEvents()
        render.assert_not_called()
        with patch.object(window, "refresh_voices") as rescan:
            window.show()
            app.processEvents()
            rescan.assert_called_once()
            window._voiceSnapshot.emit(epoch, old_options)
            app.processEvents()
            render.assert_not_called()


def test_voice_speed_buttons_use_persisted_value_and_reflect_limits(window):
    from PyQt6.QtWidgets import QToolButton

    controller = window._test_controller
    slider = _widgets(window)["voice_speed"]
    slower = window.findChild(QToolButton, "speed_slower")
    faster = window.findChild(QToolButton, "speed_faster")
    controller.voice_tuning.return_value = VoiceTuning(volume=.4, speed=1.37)
    window._load_voice_tuning(DEFAULT_VOICE)
    controller.set_voice_tuning.reset_mock()
    assert slider.value() == 137
    assert window._speed_caption.text() == "Скорость речи: 1,37×"
    faster.click()
    controller.set_voice_tuning.assert_called_once_with(DEFAULT_VOICE, .4, 1.47)
    slower.click()
    assert slider.value() == 137
    slider.setValue(50)
    assert not slower.isEnabled() and faster.isEnabled()
    slider.setValue(200)
    assert not faster.isEnabled() and slower.isEnabled()


def test_english_live_and_queue_keep_model_ids_and_user_text(app, monkeypatch):
    from PyQt6.QtWidgets import QToolButton
    from lindoma.ui import i18n
    from lindoma.ui.queue_panel import QueuePanel
    from lindoma.ui.simple_mode import TwitchSetupDialog

    monkeypatch.setattr(i18n, "_active", "en")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: [])
    monkeypatch.setattr(audio_devices, "load_output_device", lambda: "")
    monkeypatch.setattr(scanner, "current_recommendation",
                        lambda: ("piper", "нет замеров — нажмите «Калибровать»"))
    controller = MagicMock()
    controller.running = False
    win = SimpleModeWindow(controller=controller)
    panel = QueuePanel(MagicMock())
    dialog = TwitchSetupDialog(win)
    try:
        assert win._start_button.text() == "Start"
        assert win._selected_voice_id() == DEFAULT_VOICE
        assert ", local)" in win._voice_list.currentItem().text()
        assert "No measurements yet" in win._rec_label.text()
        assert win._voice_speed_row.findChild(QToolButton, "speed_faster").toolTip().startswith("Faster")
        assert win._speed_caption.text() == "Speech rate: 1× (normal)"
        assert panel.pause_btn.text() == "Pause"
        assert panel.status_label.text() == "Queue empty"
        assert dialog.windowTitle() == "Twitch setup"
        user_text = "User: Подключено: #мойканал {v0}"
        win._on_status(user_text, "info")
        assert win._status_label.text() == user_text
    finally:
        dialog.close()
        panel.close()
        win.close()


@pytest.mark.parametrize("width", (420, 490, 600, 800))
def test_audio_deep_link_never_pans_form_horizontal(app, monkeypatch, width):
    long_name = "USB Audio Device " * 40
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: [
        audio_devices.OutputDevice(index=1, name=long_name)])
    window = SimpleModeWindow(controller=MagicMock())
    window.resize(width, 500)
    window.show()
    app.processEvents()
    window.open_audio_settings()
    app.processEvents()
    scroll = window._setup_scroll
    assert scroll.horizontalScrollBar().maximum() == 0
    assert scroll.horizontalScrollBar().value() == 0
    assert scroll.widget().width() == scroll.viewport().width()
    assert window._apply_rec.width() >= window._apply_rec.minimumSizeHint().width()
    index = window._device_combo.findData(long_name)
    assert index >= 0 and long_name.strip() in window._device_combo.itemData(index, Qt.ItemDataRole.ToolTipRole)
    window.close()
