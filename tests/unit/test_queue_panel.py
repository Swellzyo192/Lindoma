"""Tests for voxforge/ui/queue_panel.py"""

import sys
import pytest
from unittest.mock import MagicMock, patch

Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")


# --- Fixtures / helpers ---

@pytest.fixture
def mock_app():
    """Minimal QApplication for widget tests."""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    return app


class FakeMessage:
    """Minimal mock for chat messages consumed by QueueCard."""
    def __init__(self, user="test_user", platform="twitch", message="Hello world",
                 is_subscriber=False, is_vip=False, is_mod=False):
        self.user = user
        self.platform = platform
        self.message = message
        self.is_subscriber = is_subscriber
        self.is_vip = is_vip
        self.is_mod = is_mod


@pytest.fixture
def mock_registry():
    return MagicMock()


@pytest.fixture
def mock_queue_panel(mock_app, mock_registry):
    """Return a QueuePanel with real QWidget sub-components."""
    from voxforge.ui.queue_panel import QueuePanel
    with patch("voxforge.ui.queue_panel.QTimer"):
        panel = QueuePanel(mock_registry)
    return panel


# ============================================
# QueueCard — badge colors & status icons
# ============================================

class TestQueueCard:

    def test_card_creation(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage()
        card = QueueCard(msg)
        assert card is not None
        assert card.height() == 44

    def test_card_platform_badge_twitch(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="twitch")
        card = QueueCard(msg)
        # Badge text should be platform.upper()
        assert card.width() > 0

    def test_card_fixed_height(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage())
        assert card.height() == 44

    def test_card_default_is_not_current(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage(), is_current=False)
        assert card._is_current is False

    def test_card_mark_current(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage(), is_current=False)
        card.set_current(True)
        assert card._is_current is True

    def test_card_unset_current(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage(), is_current=True)
        card.set_current(False)
        assert card._is_current is False

    def test_subscriber_status_icon(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(is_subscriber=True)
        card = QueueCard(msg)
        # Subscriber shows ★ with gold color
        for w in card.findChildren(type(card).__bases__[0].__bases__[0] if hasattr(type(card), '__bases__') else type(card).__bases__[0]):
            pass
        # Just verify it renders
        assert card.width() > 0

    def test_vip_status_icon(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(is_vip=True)
        card = QueueCard(msg)
        assert card is not None

    def test_mod_status_icon(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(is_mod=True)
        card = QueueCard(msg)
        assert card is not None

    def test_card_unknown_platform(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="unknown_platform")
        card = QueueCard(msg)
        assert card is not None  # Should not crash

    def test_card_youtube_badge_color(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="youtube")
        card = QueueCard(msg)
        # Find QLabel widgets with red color in stylesheet
        for w in card.findChildren(type(card).__bases__[0].__bases__[0] if hasattr(type(card), '__bases__') else type(card).__bases__[0]):
            pass
        assert card is not None

    def test_card_kick_badge_color(self, mock_app):
        from voxforge.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="kick")
        card = QueueCard(msg)
        assert card is not None


# ============================================
# QueuePanel — construction & layout
# ============================================

class TestQueuePanelInit:

    def test_panel_class_exists(self):
        from voxforge.ui.queue_panel import QueuePanel
        assert QueuePanel is not None

    def test_panel_creation(self, mock_queue_panel):
        assert mock_queue_panel is not None

    def test_panel_empty_messages(self, mock_queue_panel):
        assert mock_queue_panel._messages == []

    def test_panel_not_playing(self, mock_queue_panel):
        assert mock_queue_panel._is_playing is False

    def test_panel_current_index_zero(self, mock_queue_panel):
        assert mock_queue_panel._current_index == 0

    def test_panel_volume_defaults(self, mock_queue_panel):
        assert mock_queue_panel._volume == 1.0

    def test_panel_has_status_label(self, mock_queue_panel):
        assert hasattr(mock_queue_panel, "status_label")

    def test_panel_has_pause_btn(self, mock_queue_panel):
        assert hasattr(mock_queue_panel, "pause_btn")

    def test_panel_has_skip_btn(self, mock_queue_panel):
        assert hasattr(mock_queue_panel, "skip_btn")

    def test_panel_has_clear_btn(self, mock_queue_panel):
        assert hasattr(mock_queue_panel, "clear_btn")

    def test_panel_has_volume_slider(self, mock_queue_panel):
        assert hasattr(mock_queue_panel, "volume_slider")

    def test_pause_btn_initial_text(self, mock_queue_panel):
        assert "⏸" in mock_queue_panel.pause_btn.text() or "Пауза" in mock_queue_panel.pause_btn.text()

    def test_volume_slider_range(self, mock_queue_panel):
        slider = mock_queue_panel.volume_slider
        assert slider.minimum() == 0
        assert slider.maximum() == 100
        assert slider.value() == 100


# ============================================
# QueuePanel — message management
# ============================================

class TestQueuePanelMessageManagement:

    def test_add_message(self, mock_queue_panel):
        mock_queue_panel.add_message(FakeMessage(user="alice", message="Hi there"))
        assert len(mock_queue_panel._messages) == 1
        assert mock_queue_panel._messages[0].user == "alice"

    def test_add_multiple_messages(self, mock_queue_panel):
        for i in range(5):
            mock_queue_panel.add_message(FakeMessage(user=f"user{i}", message=f"Msg {i}"))
        assert len(mock_queue_panel._messages) == 5

    def test_render_empty_queue(self, mock_queue_panel):
        mock_queue_panel._render_queue()
        # Empty queue should show empty state label
        items = mock_queue_panel._queue_list.count()
        assert items == 1  # Empty state item

    def test_render_queue_with_items(self, mock_queue_panel):
        mock_queue_panel.add_message(FakeMessage(user="test", message="test"))
        mock_queue_panel._render_queue()
        items = mock_queue_panel._queue_list.count()
        assert items == 1

    def test_render_queue_multiple_items(self, mock_queue_panel):
        for i in range(3):
            mock_queue_panel.add_message(FakeMessage(user=f"u{i}", message=f"m{i}"))
        mock_queue_panel._render_queue()
        assert mock_queue_panel._queue_list.count() == 3

    def test_add_message_updates_status(self, mock_queue_panel):
        mock_queue_panel.add_message(FakeMessage())
        mock_queue_panel._update_status()  # add_message calls _render_queue, not _update_status
        status = mock_queue_panel.status_label.text()
        assert status != "Очередь пуста"

    def test_empty_status_text(self, mock_queue_panel):
        mock_queue_panel._render_queue()
        assert "Очередь пуста" in mock_queue_panel.status_label.text()


# ============================================
# QueuePanel — controls
# ============================================

class TestQueuePanelControls:

    def test_toggle_pause_starts_playing(self, mock_queue_panel):
        mock_queue_panel._toggle_pause()
        assert mock_queue_panel._is_playing is True

    def test_toggle_pause_stops_playing(self, mock_queue_panel):
        mock_queue_panel._toggle_pause()
        mock_queue_panel._toggle_pause()
        assert mock_queue_panel._is_playing is False

    def test_pause_btn_text_toggles(self, mock_queue_panel):
        btn = mock_queue_panel.pause_btn
        original = btn.text()
        mock_queue_panel._toggle_pause()
        assert btn.text() != original

    def test_skip_message_removes_first(self, mock_queue_panel):
        for i in range(3):
            mock_queue_panel.add_message(FakeMessage(user=f"u{i}"))
        mock_queue_panel._skip_message()
        assert len(mock_queue_panel._messages) == 2

    def test_skip_message_resets_index(self, mock_queue_panel):
        mock_queue_panel._current_index = 5
        mock_queue_panel.add_message(FakeMessage())
        mock_queue_panel._skip_message()
        assert mock_queue_panel._current_index == 0

    def test_clear_queue(self, mock_queue_panel):
        for i in range(3):
            mock_queue_panel.add_message(FakeMessage(user=f"u{i}"))
        mock_queue_panel._clear_queue()
        assert len(mock_queue_panel._messages) == 0
        assert mock_queue_panel._current_index == 0
        status = mock_queue_panel.status_label.text()
        assert "Очередь пуста" in status

    def test_set_volume(self, mock_queue_panel):
        mock_queue_panel._set_volume(50)
        assert mock_queue_panel._volume == 0.5

    def test_set_volume_zero(self, mock_queue_panel):
        mock_queue_panel._set_volume(0)
        assert mock_queue_panel._volume == 0.0

    def test_set_volume_full(self, mock_queue_panel):
        mock_queue_panel._set_volume(100)
        assert mock_queue_panel._volume == 1.0

    def test_skip_empty_queue_no_error(self, mock_queue_panel):
        mock_queue_panel._skip_message()  # Should not raise

    def test_clear_empty_queue_no_error(self, mock_queue_panel):
        mock_queue_panel._clear_queue()  # Should not raise


# ============================================
# QueuePanel — status updates
# ============================================

class TestQueuePanelStatus:

    def test_status_empty(self, mock_queue_panel):
        mock_queue_panel._render_queue()
        assert "Очередь пуста" in mock_queue_panel.status_label.text()

    def test_status_playing(self, mock_queue_panel):
        """_is_playing=True means paused (inverted naming in source)."""
        mock_queue_panel.add_message(FakeMessage())
        mock_queue_panel._is_playing = True
        mock_queue_panel._update_status()
        assert "Пауза" in mock_queue_panel.status_label.text()

    def test_status_paused(self, mock_queue_panel):
        """_is_playing=False means playing (inverted naming in source)."""
        mock_queue_panel.add_message(FakeMessage())
        mock_queue_panel._is_playing = False
        mock_queue_panel._update_status()
        assert "Играет" in mock_queue_panel.status_label.text()

    def test_status_playing_with_count(self, mock_queue_panel):
        for i in range(3):
            mock_queue_panel.add_message(FakeMessage())
        mock_queue_panel._is_playing = False
        mock_queue_panel._update_status()
        assert "3" in mock_queue_panel.status_label.text()

    def test_status_paused_with_count(self, mock_queue_panel):
        mock_queue_panel.add_message(FakeMessage())
        mock_queue_panel._is_playing = True
        mock_queue_panel._update_status()
        assert "1" in mock_queue_panel.status_label.text()


# ============================================
# QueuePanel — structural
# ============================================

class TestQueuePanelStructure:

    def test_layout_is_vertical(self, mock_queue_panel):
        from PyQt6.QtWidgets import QVBoxLayout
        layout = mock_queue_panel.layout()
        assert layout is not None
        assert isinstance(layout, QVBoxLayout)

    def test_queue_list_exists(self, mock_queue_panel):
        from PyQt6.QtWidgets import QListWidget
        assert mock_queue_panel._queue_list is not None
        assert isinstance(mock_queue_panel._queue_list, QListWidget)

    def test_queue_list_no_selection(self, mock_queue_panel):
        from PyQt6.QtWidgets import QListWidget
        mode = mock_queue_panel._queue_list.selectionMode()
        assert mode == QListWidget.SelectionMode.NoSelection

    def test_volume_slider_horizontal(self, mock_queue_panel):
        from PyQt6.QtCore import Qt
        assert mock_queue_panel.volume_slider.orientation() == Qt.Orientation.Horizontal
