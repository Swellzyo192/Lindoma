"""Simple-mode window smoke tests (ШАГ 6).

Skipped in CI: PyQt6 is installed there but the runner lacks libEGL.so.1,
so the import fails; the module-level skip below catches any ImportError.
Covers: window creates, exactly five widgets present, voice list populated
with the curated set and the default selected, Старт/Стоп call the
controller, volume slider forwards to the controller, status bridge updates
the status line, close stops the controller.
"""

from __future__ import annotations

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


def _five_widgets(win: SimpleModeWindow):
    central = win.centralWidget()
    assert central is not None
    edits = central.findChildren(QLineEdit)
    lists = central.findChildren(QListWidget)
    sliders = central.findChildren(QSlider)
    buttons = central.findChildren(QPushButton)
    labels = central.findChildren(QLabel)
    return edits, lists, sliders, buttons, labels


class TestSimpleModeWindow:
    def test_window_creates(self, window):
        assert window.windowTitle() == "VoxForge — простой режим"
        assert window.isVisible() is False  # shown by the caller, not by __init__

    def test_exactly_five_widgets(self, window):
        edits, lists, sliders, buttons, labels = _five_widgets(window)
        assert len(edits) == 1, "ровно одно поле канала"
        assert len(lists) == 1, "ровно один список голосов"
        assert len(sliders) == 1, "ровно один слайдер громкости"
        assert len(buttons) == 1, "ровно одна кнопка Старт/Стоп"
        assert len(labels) == 1, "ровно одна строка статуса"

    def test_voice_list_populated_with_curated_set(self, window):
        _, lists, _, _, _ = _five_widgets(window)
        voice_list = lists[0]
        assert voice_list.count() == len(CURATED_VOICES)
        ids = [voice_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(voice_list.count())]
        assert ids == [option.id for option in CURATED_VOICES]

    def test_default_voice_selected(self, window):
        _, lists, _, _, _ = _five_widgets(window)
        voice_list = lists[0]
        current = voice_list.currentItem()
        assert current is not None
        assert current.data(Qt.ItemDataRole.UserRole) == DEFAULT_VOICE

    def test_start_button_calls_controller_start(self, window):
        controller = window._test_controller
        edits, _, _, buttons, _ = _five_widgets(window)
        edits[0].setText("testchan")
        buttons[0].click()
        controller.start.assert_called_once_with("testchan", DEFAULT_VOICE)
        assert buttons[0].text() == "Стоп"

    def test_stop_button_calls_controller_stop(self, window):
        controller = window._test_controller
        _, _, _, buttons, _ = _five_widgets(window)
        # First click starts, second stops.
        buttons[0].click()
        controller.start.assert_called_once()
        buttons[0].click()
        controller.stop.assert_called_once_with()
        assert buttons[0].text() == "Старт"

    def test_volume_slider_forwards_to_controller(self, window):
        controller = window._test_controller
        _, _, sliders, _, _ = _five_widgets(window)
        slider = sliders[0]
        slider.setValue(50)
        controller.set_volume.assert_called_with(0.5)
        slider.setValue(0)
        controller.set_volume.assert_called_with(0.0)

    def test_status_bridge_updates_status_line(self, window, app):
        _, _, _, _, labels = _five_widgets(window)
        status_label = labels[0]
        window._bridge.status.emit("Подключено: #testchan", "info")
        app.processEvents()
        assert status_label.text() == "Подключено: #testchan"
        window._bridge.status.emit("Сеть недоступна", "error")
        app.processEvents()
        assert status_label.text() == "Сеть недоступна"
        assert "#d13438" in status_label.styleSheet()

    def test_close_event_stops_controller(self, window):
        controller = window._test_controller
        _, _, _, buttons, _ = _five_widgets(window)
        buttons[0].click()  # start
        controller.stop.reset_mock()
        window.close()
        controller.stop.assert_called_once_with()
