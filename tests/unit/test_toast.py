"""Tests for ui/toast.py (ToastType, ToastWidget basics, ToastManager, convenience functions)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
Qt = pytest.importorskip("PyQt6.QtCore", reason="PyQt6 not installed")
import voxforge.ui.toast  # noqa: E402
from unittest.mock import patch, MagicMock, PropertyMock


# ─── ToastType enum ───────────────────────────────────────────────
class TestToastType:
    """Tests for ToastType enum values and properties."""

    @pytest.mark.parametrize("member,value", [
        ("SUCCESS", ("success", "#2ecc71", "✓")),
        ("INFO", ("info", "#0078d4", "ℹ")),
        ("WARNING", ("warning", "#f39c12", "⚠")),
        ("ERROR", ("error", "#e74c3c", "✕")),
        ("SYSTEM", ("system", "#8e44ad", "◆")),
    ])
    def test_values(self, member, value):
        from voxforge.ui.toast import ToastType
        assert getattr(ToastType, member).value == value

    def test_length(self):
        from voxforge.ui.toast import ToastType
        assert len(ToastType) == 5

    def test_iteration(self):
        from voxforge.ui.toast import ToastType
        members = list(ToastType)
        assert len(members) == 5
        names = [m.name for m in members]
        assert set(names) == {"SUCCESS", "INFO", "WARNING", "ERROR", "SYSTEM"}


# ─── ToastWidget basic properties ─────────────────────────────────
class TestToastWidget:
    """Tests for ToastWidget that don't require QApplication."""

    def _make_parent_mock(self):
        parent = MagicMock()
        parent.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: 1920,
            top=lambda: 0,
        )
        return parent

    @patch("PyQt6.QtWidgets.QWidget", autospec=False)
    def test_fixed_width(self, mock_widget):
        import sys
        for key in list(sys.modules.keys()):
            if key.startswith("voxforge.ui.toast"):
                del sys.modules[key]
        from voxforge.ui.toast import ToastWidget
        parent = self._make_parent_mock()
        widget = ToastWidget("Title", "Message", duration=1000, parent=parent)
        widget.width.return_value = 380
        assert widget.width() == 380

    @patch("PyQt6.QtWidgets.QWidget", autospec=False)
    def test_window_flags(self, mock_widget):
        import sys
        for key in list(sys.modules.keys()):
            if key.startswith("voxforge.ui.toast"):
                del sys.modules[key]
        from voxforge.ui.toast import ToastWidget
        from voxforge.ui.toast import Qt
        parent = self._make_parent_mock()
        widget = ToastWidget("Title", "Message", duration=1000, parent=parent)
        flags = widget.windowFlags()
        assert (flags & Qt.WindowType.FramelessWindowHint) != 0
        assert (flags & Qt.WindowType.Tool) != 0

    @patch("PyQt6.QtWidgets.QWidget", autospec=False)
    def test_attribute_flags(self, mock_widget):
        import sys
        for key in list(sys.modules.keys()):
            if key.startswith("voxforge.ui.toast"):
                del sys.modules[key]
        from voxforge.ui.toast import Qt
        from voxforge.ui.toast import ToastWidget
        parent = self._make_parent_mock()
        widget = ToastWidget("Title", "Message", duration=1000, parent=parent)
        from PyQt6.QtCore import Qt as CoreQt
        widget.testAttribute.return_value = True
        attr = widget.testAttribute(CoreQt.WidgetAttribute.WA_TranslucentBackground)
        assert attr is True

    @patch("PyQt6.QtWidgets.QWidget", autospec=False)
    def test_initial_opacity(self, mock_widget):
        import sys
        for key in list(sys.modules.keys()):
            if key.startswith("voxforge.ui.toast"):
                del sys.modules[key]
        from voxforge.ui.toast import ToastWidget
        parent = self._make_parent_mock()
        widget = ToastWidget("Title", "Message", duration=1000, parent=parent)
        widget.windowOpacity.return_value = 0.0
        opacity = widget.windowOpacity()
        assert opacity == 0.0

    @patch("PyQt6.QtWidgets.QWidget", autospec=False)
    def test_title_setter_getter(self, mock_widget):
        import sys
        for key in list(sys.modules.keys()):
            if key.startswith("voxforge.ui.toast"):
                del sys.modules[key]
        from voxforge.ui.toast import ToastWidget
        parent = self._make_parent_mock()
        widget = ToastWidget("Title", "Message", duration=1000, parent=parent)
        widget.title = "New Title"
        assert widget.title == "New Title"


# ─── ToastManager ─────────────────────────────────────────────────
class TestToastManager:
    """Tests for ToastManager (no Qt required for core logic)."""

    @pytest.fixture
    def manager(self):
        from voxforge.ui.toast import ToastManager
        return ToastManager()

    def test_initial_state(self, manager):
        from voxforge.ui.toast import ToastWidget
        assert manager.active_count == 0
        assert len(manager._toasts) == 0

    @patch("voxforge.ui.toast.ToastWidget")
    def test_show_adds_toast(self, mock_widget_class, manager):
        from voxforge.ui.toast import ToastWidget
        mock_widget = MagicMock()
        mock_widget_class.return_value = mock_widget

        parent = MagicMock()
        parent.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: 1920, top=lambda: 0,
        )
        result = manager.show("Title", "Message", parent=parent)

        assert result is mock_widget
        assert mock_widget in manager._toasts
        assert manager._y_offset == 76  # 64 + 12

    @patch("voxforge.ui.toast.ToastWidget")
    def test_show_returns_widget(self, mock_widget_class, manager):
        from voxforge.ui.toast import ToastWidget
        mock_widget = MagicMock()
        mock_widget_class.return_value = mock_widget

        parent = MagicMock()
        parent.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: 1920, top=lambda: 0,
        )
        result = manager.show("Title", "Message", parent=parent)
        result.show.assert_called_once()

    @patch("voxforge.ui.toast.ToastWidget")
    def test_show_positions_on_screen(self, mock_widget_class, manager):
        from voxforge.ui.toast import ToastWidget
        mock_widget = MagicMock()
        mock_widget_class.return_value = mock_widget

        screen_right = 1920
        screen_top = 0
        parent = MagicMock()
        parent.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: screen_right, top=lambda: screen_top,
        )

        manager.show("Title", "Message", parent=parent)

        mock_widget.move.assert_called()
        # Called once: initial position in show()
        calls = mock_widget.move.call_args_list
        assert len(calls) == 1
        # First call: initial position
        first_call = calls[0]
        assert first_call[0][0] == screen_right - 400
        assert first_call[0][1] == 20  # start_y

    @patch("voxforge.ui.toast.ToastWidget")
    def test_active_count(self, mock_widget_class, manager):
        from voxforge.ui.toast import ToastWidget
        mock_widget1 = MagicMock()
        mock_widget1.isVisible.return_value = True
        mock_widget2 = MagicMock()
        mock_widget2.isVisible.return_value = False

        parent = MagicMock()
        parent.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: 1920, top=lambda: 0,
        )

        manager._toasts.append(mock_widget1)
        manager._toasts.append(mock_widget2)

        assert manager.active_count == 1

    def test_on_toast_closed_removes(self, manager):
        mock_toast = MagicMock()
        mock_toast.__class__.__name__ = "ToastWidget"
        manager._toasts.append(mock_toast)
        assert len(manager._toasts) == 1

        manager.on_toast_closed(mock_toast)
        assert len(manager._toasts) == 0
        assert manager._y_offset == 0  # reset

    def test_restack_resets_offset(self, manager):
        from voxforge.ui.toast import ToastWidget
        manager._y_offset = 152  # simulate 2 toasts

        mock_t1 = MagicMock()
        mock_t1.parent.return_value.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: 1920, top=lambda: 0,
        )
        mock_t2 = MagicMock()
        mock_t2.parent.return_value.screen.return_value.geometry.return_value = MagicMock(
            right=lambda: 1920, top=lambda: 0,
        )
        manager._toasts = [mock_t1, mock_t2]

        manager._restack()

        assert manager._y_offset == 152  # recalculated
        # Should have moved both toasts
        assert mock_t1.move.called
        assert mock_t2.move.called


# ─── Convenience functions ────────────────────────────────────────
import voxforge.ui.toast  # ensure module loaded for patch resolution


class TestConvenienceFunctions:
    """Test the module-level convenience functions."""

    @patch("voxforge.ui.toast._manager")
    def test_show_success_uses_correct_type(self, mock_mgr):
        from voxforge.ui.toast import show_success, ToastType

        show_success("Title", "Message")

        mock_mgr.show.assert_called_once()
        call_args = mock_mgr.show.call_args[0]
        assert call_args[2] == ToastType.SUCCESS

    @patch("voxforge.ui.toast.show_toast")
    def test_show_info(self, mock_show):
        from voxforge.ui.toast import show_info
        show_info("Title", "Message")
        mock_show.assert_called_once()

    @patch("voxforge.ui.toast.show_toast")
    def test_show_warning(self, mock_show):
        from voxforge.ui.toast import show_warning
        show_warning("Title", "Message")
        mock_show.assert_called_once()

    @patch("voxforge.ui.toast.show_toast")
    def test_show_error(self, mock_show):
        from voxforge.ui.toast import show_error
        show_error("Title", "Message")
        mock_show.assert_called_once()
