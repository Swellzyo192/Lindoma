"""Tests for lindoma/ui/main_window.py"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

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

    with (
        patch("lindoma.ui.main_window.VoicePicker") as MockVP,
        patch("lindoma.ui.main_window.QueuePanel") as MockQP,
    ):
        vp = QWidget()
        qp = QWidget()
        MockVP.return_value = vp
        MockQP.return_value = qp
        from lindoma.ui.main_window import MainWindow

        window = MainWindow(mock_registry)
        window.voice_picker = vp
        window.queue_panel = qp
        return window


# ============================================
# Main workspace
# ============================================


class TestMainWindowInit:
    def test_main_window_class_exists(self):
        from lindoma.ui.main_window import MainWindow

        assert MainWindow is not None

    def test_window_title(self, main_window):
        assert main_window.windowTitle() == "Lindoma — Multi-Engine Chat TTS"

    def test_default_resize(self, main_window):
        area = main_window.screen().availableGeometry()
        assert main_window.width() == min(1000, max(1, area.width() - 24))
        assert main_window.height() == min(740, max(1, area.height() - 56))

    def test_initial_opacity(self, main_window):
        assert main_window.windowOpacity() == 1.0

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
        from PyQt6.QtWidgets import QApplication

        assert QApplication.instance().styleSheet() != ""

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
        assert "ffaaaa" in main_window._status_dot.styleSheet()

    def test_set_status_warning_triggers_yellow_dot(self, main_window):
        main_window.set_status("Пауза")
        assert "f2cb78" in main_window._status_dot.styleSheet()

    def test_set_status_playing_triggers_green_dot(self, main_window):
        main_window.set_status("Играет")
        assert "82e3bd" in main_window._status_dot.styleSheet()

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

        right_titles = [
            w.text()
            for w in main_window.centralWidget().findChildren(QLabel)
            if "Очередь" in w.text()
        ]
        assert len(right_titles) >= 1


def test_width_changes_panel_orientation(main_window, mock_app):
    from PyQt6.QtCore import Qt

    main_window.show()
    main_window.resize(700, 780)
    mock_app.processEvents()
    assert main_window.splitter.orientation() == Qt.Orientation.Vertical
    main_window.resize(1000, 720)
    mock_app.processEvents()
    assert main_window.splitter.orientation() == Qt.Orientation.Horizontal
    main_window.close()


def test_selection_before_session_is_applied_once(main_window):
    from unittest.mock import Mock, patch

    from PyQt6.QtWidgets import QWidget

    session = QWidget()
    session.select_voice = Mock()
    main_window._on_catalog_voice_selected("silero_ru_baya")
    with patch("lindoma.ui.main_window.SimpleModeWindow", return_value=session):
        main_window.simple_button.click()
        main_window.simple_button.click()
    session.select_voice.assert_called_once_with("silero_ru_baya")
    assert main_window._simple_window is session
    main_window.close()


def test_real_panels_reflow_after_window_is_shown(mock_app, mock_registry):
    """A mocked inner QWidget cannot detect Qt clamping the actual window width."""
    from PyQt6.QtCore import Qt

    from lindoma.ui.main_window import MainWindow

    mock_registry.languages = ["Русский"]
    mock_registry.available_sources = []
    mock_registry.filter_voices.return_value = []
    w = MainWindow(mock_registry)
    try:
        w.show()
        for width, orientation in (
            (1080, Qt.Orientation.Horizontal),
            (720, Qt.Orientation.Vertical),
            (480, Qt.Orientation.Vertical),
            (1080, Qt.Orientation.Horizontal),
        ):
            w.resize(width, 720)
            mock_app.processEvents()
            assert w.width() == width
            assert w.splitter.orientation() == orientation
            assert w.workspace.horizontalScrollBar().maximum() == 0
    finally:
        w.close()


def test_session_kind_not_chat_content_drives_status(main_window):
    main_window._session_status("private chat", "reconnecting")
    assert main_window.status_label.text() == "Восстанавливаем соединение"
    main_window._session_status("private chat", "info")
    assert main_window.status_label.text() == "Восстанавливаем соединение"


def test_rejected_voice_does_not_report_success(main_window):
    main_window._simple_window = MagicMock()
    main_window._simple_window.select_voice.return_value = False
    main_window._on_catalog_voice_selected("not-installed")
    assert "не применён" in main_window.statusBar().currentMessage()


def test_checkmark_asset_is_loadable_in_every_theme(mock_app):
    from PyQt6.QtGui import QPixmap

    from lindoma.ui.theme import ACCENTS, MODES, Appearance, palette_for, stylesheet_for

    for mode in MODES:
        for accent in ACCENTS:
            tokens = palette_for(Appearance(mode, accent))
            assert not QPixmap(tokens.CHECKMARK).isNull()
            css = stylesheet_for(tokens)
            assert "QCheckBox:focus { border-color:" in css
            assert tokens.CHECKMARK in css


def test_close_waits_asynchronously_for_catalog_downloads(main_window, mock_app, monkeypatch):
    from unittest.mock import Mock

    drain = Mock(side_effect=[False, True])
    monkeypatch.setattr("lindoma.ui.main_window.request_catalog_shutdown", drain)
    main_window.show()
    assert not main_window.close()
    assert main_window.isVisible()
    assert main_window._close_timer.isActive()
    main_window._retry_close()
    mock_app.processEvents()
    assert not main_window.isVisible()
    assert not main_window._close_timer.isActive()
    assert drain.call_count == 2


def test_master_gain_before_session_is_preserved(mock_app, mock_registry, monkeypatch):
    from unittest.mock import Mock, patch

    from PyQt6.QtWidgets import QWidget

    from lindoma.ui.main_window import MainWindow
    from lindoma.ui.preview_controller import preview_controller

    with patch("lindoma.ui.main_window.VoicePicker", return_value=QWidget()):
        w = MainWindow(mock_registry)
    session = QWidget()
    session.controller = Mock(running=False, paused=False, volume=0.8, pending_messages=[])
    session.reflect_master_volume = Mock()
    session.controller.set_volume.side_effect = lambda value: setattr(
        session.controller, "volume", value
    )
    try:
        assert w.queue_panel.volume_slider.isEnabled()
        w.queue_panel.volume_slider.setValue(0)
        assert preview_controller()._gain == 0
        with patch("lindoma.ui.main_window.SimpleModeWindow", return_value=session):
            w._open_simple_mode()
        session.controller.set_volume.assert_called_with(0.0)
        session.reflect_master_volume.assert_called_with(0)
        assert w.queue_panel.volume_slider.value() == 0
    finally:
        w.close()


def test_close_waits_for_active_native_preview(main_window, mock_app, monkeypatch):
    from unittest.mock import Mock

    from lindoma.ui.preview_controller import preview_controller

    preview = preview_controller()
    owner = object()
    stop = preview.begin(owner)
    assert stop is not None
    monkeypatch.setattr("lindoma.ui.main_window.request_catalog_shutdown", Mock(return_value=True))
    main_window.show()
    preview._playback.set()
    try:
        assert not main_window.close()
        assert stop.is_set() and main_window.isVisible()
        assert main_window._close_timer.isActive()
        preview._playback.clear()
        preview.finish(owner)
        main_window._retry_close()
        mock_app.processEvents()
        assert not main_window.isVisible()
    finally:
        preview._playback.clear()
        preview.finish(owner)
        main_window.close()


def test_short_window_keeps_test_composer_without_stream_connections(main_window, mock_app):
    main_window.resize(480, 460)
    main_window.show()
    main_window.tabs.setCurrentWidget(main_window.manual_chat)
    mock_app.processEvents()
    assert main_window.height() == 460
    assert main_window.manual_chat.input.isVisible()
    assert not main_window.connections.isVisible()
    main_window.tabs.setCurrentWidget(main_window.workspace)
    assert main_window.connections.isVisible()
    main_window.close()
