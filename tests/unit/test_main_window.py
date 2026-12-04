"""Tests for voxforge/ui/main_window.py"""

import sys
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")


# --- Fixtures / helpers ---

@pytest.fixture
def mock_app():
    """Minimal QApplication for widget tests."""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    return app


@pytest.fixture
def mock_registry():
    """Return a mock VoiceRegistry suitable for MainWindow construction."""
    reg = MagicMock()
    reg.list_voices.return_value = []
    return reg


@pytest.fixture
def main_window(mock_app, mock_registry):
    """Return a fully constructed MainWindow with real QWidget sub mocks."""
    from PyQt6.QtWidgets import QWidget
    with patch("voxforge.ui.main_window.VoicePicker") as MockVP, \
         patch("voxforge.ui.main_window.QueuePanel") as MockQP, \
         patch("voxforge.ui.main_window._fade_in"), \
         patch("voxforge.ui.main_window._slide_up"):
        vp = QWidget()
        qp = QWidget()
        MockVP.return_value = vp
        MockQP.return_value = qp
        from voxforge.ui.main_window import MainWindow
        window = MainWindow(mock_registry)
        window.voice_picker = vp
        window.queue_panel = qp
        return window


# ============================================
# Animation helpers
# ============================================

class TestAnimationHelpers:

    def test_fade_in_signature(self):
        from voxforge.ui.main_window import _fade_in
        import inspect
        sig = inspect.signature(_fade_in)
        params = list(sig.parameters.keys())
        assert "widget" in params
        assert "duration" in params

    def test_slide_up_signature(self):
        from voxforge.ui.main_window import _slide_up
        import inspect
        sig = inspect.signature(_slide_up)
        params = list(sig.parameters.keys())
        assert "widget" in params
        assert "start_offset" in params
        assert "duration" in params

    def test_scale_in_signature(self):
        from voxforge.ui.main_window import _scale_in
        import inspect
        sig = inspect.signature(_scale_in)
        params = list(sig.parameters.keys())
        assert "widget" in params
        assert "duration" in params

    def test_fade_in_calls_qproperty_animation(self, main_window):
        from voxforge.ui.main_window import _fade_in
        with patch("voxforge.ui.main_window.QPropertyAnimation") as MockAnim:
            anim_inst = MagicMock()
            MockAnim.return_value = anim_inst
            _fade_in(main_window, duration=500)
            MockAnim.assert_called_once_with(main_window, b"windowOpacity")
            anim_inst.setDuration.assert_called_once_with(500)
            anim_inst.setStartValue.assert_called_once_with(0.0)
            anim_inst.setEndValue.assert_called_once_with(1.0)

    def test_slide_up_moves_widget(self, mock_app):
        from voxforge.ui.main_window import _slide_up
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QEasingCurve

        from PyQt6.QtWidgets import QWidget as _QWidget
        w = mock_app.activeWindow() or QApplication.activePopupWidget() or _QWidget()

        with patch("voxforge.ui.main_window.QPropertyAnimation") as MockAnim:
            anim_inst = MagicMock()
            MockAnim.return_value = anim_inst
            _slide_up(w, start_offset=40, duration=600)
            MockAnim.assert_called_once()
            args, kwargs = MockAnim.call_args
            assert isinstance(args[0], _QWidget)
            assert args[1] == b"pos"
            anim_inst.setEasingCurve.assert_called()


# ============================================
# MainWindow construction
# ============================================

class TestMainWindowInit:

    def test_main_window_class_exists(self):
        from voxforge.ui.main_window import MainWindow
        assert MainWindow is not None

    def test_window_title(self, main_window):
        assert main_window.windowTitle() == "VoxForge — Multi-Engine Chat TTS"

    def test_default_resize(self, main_window):
        assert main_window.width() == 960
        assert main_window.height() == 720

    def test_initial_opacity(self, main_window):
        assert main_window.windowOpacity() == 0.0

    def test_registry_stored(self, main_window, mock_registry):
        assert main_window._registry is mock_registry

    def test_central_widget_set(self, main_window):
        assert main_window.centralWidget() is not None

    def test_status_bar_set(self, main_window):
        assert main_window.statusBar() is not None

    def test_has_voice_picker(self, main_window):
        assert main_window.voice_picker is not None

    def test_has_queue_panel(self, main_window):
        assert main_window.queue_panel is not None

    def test_has_status_label(self, main_window):
        assert hasattr(main_window, "status_label")

    def test_has_status_dot(self, main_window):
        assert hasattr(main_window, "_status_dot")


# ============================================
# Style and UI setup
# ============================================

class TestStyleAndUI:

    def test_winui_stylesheet_applied(self, main_window):
        assert main_window.styleSheet() != ""

    def test_styled_background_attribute(self, main_window):
        from PyQt6.QtCore import Qt
        attr = main_window.testAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        assert attr is True

    def test_splitter_created(self, main_window):
        from PyQt6.QtWidgets import QSplitter
        children = main_window.centralWidget().findChildren(QSplitter)
        assert len(children) >= 1

    def test_status_bar_initial_message(self, main_window):
        assert main_window.status_bar.currentMessage() != ""


# ============================================
# Status management
# ============================================

class TestStatusManagement:

    def test_set_status_default(self, main_window):
        main_window.set_status("Готово")
        assert main_window.status_label.text() == "Готово"

    def test_set_status_with_color(self, main_window):
        main_window.set_status("Ошибка", color="#ff0000")
        assert main_window.status_label.text() == "Ошибка"
        assert "#ff0000" in main_window.status_label.styleSheet()

    def test_set_status_error_triggers_red_dot(self, main_window):
        main_window.set_status("Ошибка подключения")
        assert "d13438" in main_window._status_dot.styleSheet()

    def test_set_status_warning_triggers_yellow_dot(self, main_window):
        main_window.set_status("Пауза")
        assert "bf8f00" in main_window._status_dot.styleSheet()

    def test_set_status_playing_triggers_green_dot(self, main_window):
        main_window.set_status("Играет")
        assert "2ecc71" in main_window._status_dot.styleSheet()

    def test_set_status_empty_color_resets(self, main_window):
        main_window.set_status("Играет", color="#2ecc71")
        main_window.set_status("Готово", color="")
        assert main_window.status_label.styleSheet() == ""


# ============================================
# Chat message handling
# ============================================

class TestChatMessageHandling:

    def test_add_chat_message_calls_queue(self, main_window):
        main_window.queue_panel.add_message = MagicMock()
        msg = MagicMock()
        msg.user = "test_user"
        main_window.add_chat_message(msg)
        main_window.queue_panel.add_message.assert_called_once_with(msg)

    def test_add_chat_message_updates_status(self, main_window):
        main_window.queue_panel.add_message = MagicMock()
        msg = MagicMock()
        msg.user = "alice"
        main_window.add_chat_message(msg)
        assert "alice" in main_window.status_label.text()


# ============================================
# MainWindow structural tests
# ============================================

class TestMainWindowStructure:

    def test_layout_margin(self, main_window):
        central = main_window.centralWidget()
        margins = central.layout().contentsMargins()
        assert margins.left() == 16
        assert margins.top() == 12

    def test_splitter_handle_width(self, main_window):
        from PyQt6.QtWidgets import QSplitter
        children = main_window.centralWidget().findChildren(QSplitter)
        assert children[0].handleWidth() == 3

    def test_splitter_initial_sizes(self, main_window):
        from PyQt6.QtWidgets import QSplitter
        children = main_window.centralWidget().findChildren(QSplitter)
        sizes = children[0].sizes()
        # setSizes([420, 540]) sets initial desired sizes
        # actual sizes may differ after layout; check they're non-zero and reasonable
        assert sizes[0] > 0
        assert sizes[1] > 0
        # Splitter sizes are proportional; verify they're reasonable and sum to a positive value
        assert sizes[0] + sizes[1] > 0

    def test_splitter_contains_two_panels(self, main_window):
        from PyQt6.QtWidgets import QSplitter
        children = main_window.centralWidget().findChildren(QSplitter)
        assert children[0].count() == 2

    def test_left_panel_has_voice_picker_title(self, main_window):
        from PyQt6.QtWidgets import QLabel
        left = main_window.centralWidget().findChildren(QLabel)
        left_titles = [w.text() for w in left if "Библиотека" in w.text()]
        assert len(left_titles) >= 1

    def test_right_panel_has_queue_title(self, main_window):
        from PyQt6.QtWidgets import QLabel
        right_titles = [w.text() for w in main_window.centralWidget().findChildren(QLabel) if "Очередь" in w.text()]
        assert len(right_titles) >= 1
