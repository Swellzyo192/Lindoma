"""Simple-mode window smoke tests (ШАГ 6, расширено ШАГ 8).

Skipped in CI when PyQt6 cannot import (module-level skip below).
Covers: window creates, the step-8 widget set is present (five core widgets
plus the recommendation line and «Калибровать» button), voice list populated
with the curated set and the default selected, Старт/Стоп call the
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
        QLabel,
        QLineEdit,
        QListWidget,
        QPushButton,
        QSlider,
    )
except ImportError as exc:  # pragma: no cover - CI without Qt libs
    pytest.skip(f"PyQt6 not usable: {exc}", allow_module_level=True)

from voxforge.core.runtime import CURATED_VOICES, DEFAULT_VOICE  # noqa: E402
from voxforge.hardware import scanner  # noqa: E402
from voxforge.ui.simple_mode import SimpleModeWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture()
def window(app):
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
        "voice_list": central.findChild(QListWidget, "voice_list"),
        "volume": central.findChild(QSlider, "volume"),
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
        assert window.windowTitle() == "VoxForge — простой режим"
        assert window.isVisible() is False  # shown by the caller, not by __init__

    def test_widget_set_step8(self, window):
        w = _widgets(window)
        for name in (
            "channel",
            "voice_list",
            "volume",
            "start_stop",
            "status",
            "recommendation",
            "calibrate",
        ):
            assert w[name] is not None, f"виджет {name} отсутствует"
        edits, lists, sliders, buttons, labels = _counts(window)
        assert edits == 1, "ровно одно поле канала"
        assert lists == 1, "ровно один список голосов"
        assert sliders == 1, "ровно один слайдер громкости"
        assert buttons == 2, "кнопка Старт/Стоп + кнопка Калибровать"
        assert labels == 2, "строка статуса + строка рекомендации"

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
        controller.start.assert_called_once_with("testchan", DEFAULT_VOICE)
        assert start.text() == "Стоп"

    def test_stop_button_calls_controller_stop(self, window):
        controller = window._test_controller
        start = _widgets(window)["start_stop"]
        # First click starts, second stops.
        start.click()
        controller.start.assert_called_once()
        start.click()
        controller.stop.assert_called_once_with()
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
        assert "#d13438" in status_label.styleSheet()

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
        start.click()  # start
        controller.stop.reset_mock()
        window.close()
        controller.stop.assert_called_once_with()
