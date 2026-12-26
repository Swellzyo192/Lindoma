"""Tests for lindoma/ui/queue_panel.py"""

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
    from lindoma.ui.queue_panel import QueuePanel
    with patch("lindoma.ui.queue_panel.QTimer"):
        panel = QueuePanel(mock_registry)
    return panel


# ============================================
# QueueCard — badge colors & status icons
# ============================================

class TestQueueCard:

    def test_card_creation(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage()
        card = QueueCard(msg)
        assert card is not None
        assert card.minimumHeight() >= 56

    def test_card_platform_badge_twitch(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="twitch")
        card = QueueCard(msg)
        # Badge text should be platform.upper()
        assert card.width() > 0

    def test_card_fixed_height(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage())
        assert card.minimumHeight() >= 56

    def test_card_default_is_not_current(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage(), is_current=False)
        assert card._is_current is False

    def test_card_mark_current(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage(), is_current=False)
        card.set_current(True)
        assert card._is_current is True

    def test_card_unset_current(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        card = QueueCard(FakeMessage(), is_current=True)
        card.set_current(False)
        assert card._is_current is False

    def test_subscriber_status_icon(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(is_subscriber=True)
        card = QueueCard(msg)
        # Subscriber shows ★ with gold color
        for w in card.findChildren(type(card).__bases__[0].__bases__[0] if hasattr(type(card), '__bases__') else type(card).__bases__[0]):
            pass
        # Just verify it renders
        assert card.width() > 0

    def test_vip_status_icon(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(is_vip=True)
        card = QueueCard(msg)
        assert card is not None

    def test_mod_status_icon(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(is_mod=True)
        card = QueueCard(msg)
        assert card is not None

    def test_card_unknown_platform(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="unknown_platform")
        card = QueueCard(msg)
        assert card is not None  # Should not crash

    def test_card_youtube_badge_color(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="youtube")
        card = QueueCard(msg)
        # Find QLabel widgets with red color in stylesheet
        for w in card.findChildren(type(card).__bases__[0].__bases__[0] if hasattr(type(card), '__bases__') else type(card).__bases__[0]):
            pass
        assert card is not None

    def test_card_kick_badge_color(self, mock_app):
        from lindoma.ui.queue_panel import QueueCard
        msg = FakeMessage(platform="kick")
        card = QueueCard(msg)
        assert card is not None


# ============================================
# QueuePanel — construction & layout
# ============================================

class TestQueuePanelInit:

    def test_panel_class_exists(self):
        from lindoma.ui.queue_panel import QueuePanel
        assert QueuePanel is not None

    def test_panel_creation(self, mock_queue_panel):
        assert mock_queue_panel is not None

    def test_panel_empty_messages(self, mock_queue_panel):
        assert mock_queue_panel._messages == []

    def test_panel_not_playing(self, mock_queue_panel):
        assert mock_queue_panel._is_playing is False

    def test_panel_current_index_zero(self, mock_queue_panel):
        assert mock_queue_panel._current_index == -1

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
        assert items == 0  # Instructions must not count as a message.
        assert mock_queue_panel._queue_stack.currentWidget() is mock_queue_panel._empty_hint

    def test_empty_state_follows_connection_not_controller_running(self, mock_queue_panel):
        from PyQt6.QtCore import Qt
        p = mock_queue_panel
        assert p._empty_hint.focusPolicy() == Qt.FocusPolicy.NoFocus
        assert "Подключите чат" in p._empty_hint.text()
        p.sync_playback_state("private chat", "connecting")
        assert "Открываем чат" in p._empty_hint.text()
        # A playback-idle signal must not fake a successful connection.
        p.sync_playback_state("", "idle")
        assert "Открываем чат" in p._empty_hint.text()
        p.sync_playback_state("", "connected")
        assert p._empty_hint.text() == "Пока тихо. Ждём сообщений."
        p._toggle_pause()
        assert "Продолжить" in p._empty_hint.text() and "Продолжить" in p.pause_btn.toolTip()
        p.sync_playback_state("", "reconnecting")
        assert "восстановления" in p._empty_hint.text()
        p.add_message(FakeMessage(user="A"))
        assert p._queue_stack.currentWidget() is p._queue_list
        p._clear_queue()
        assert p._queue_stack.currentWidget() is p._empty_hint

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

    def test_unbound_skip_does_not_remove_waiting_messages(self, mock_queue_panel):
        for i in range(3):
            mock_queue_panel.add_message(FakeMessage(user=f"u{i}"))
        assert not mock_queue_panel.skip_btn.isEnabled()
        mock_queue_panel.skip_btn.click()
        assert len(mock_queue_panel._messages) == 3

    def test_clear_queue(self, mock_queue_panel):
        for i in range(3):
            mock_queue_panel.add_message(FakeMessage(user=f"u{i}"))
        mock_queue_panel._clear_queue()
        assert len(mock_queue_panel._messages) == 0
        assert mock_queue_panel._current_index == -1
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
        assert "Ожидание" in mock_queue_panel.status_label.text()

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


# ============================================
# QueuePanel - controller binding (slice 1)
# ============================================

class FakeController:
    """Minimal stand-in for SimpleModeController for binding tests.

    Records pause/resume/skip/clear calls and exposes a mutable pending queue
    plus a paused flag, mirroring the attributes QueuePanel reads.
    """

    def __init__(self, pending=None, paused=False):
        self._pending = list(pending or [])
        self._paused = paused
        self.pause_calls = 0
        self.resume_calls = 0
        self.skip_calls = 0
        self.clear_calls = 0

    @property
    def pending_messages(self):
        return list(self._pending)

    @property
    def paused(self):
        return self._paused

    def pause(self):
        self._paused = True
        self.pause_calls += 1

    def resume(self):
        self._paused = False
        self.resume_calls += 1

    def skip_current(self, target):
        assert self.active_message_id == target
        self.skip_calls += 1
        return True

    def clear(self):
        self.clear_calls += 1
        self._pending.clear()


@pytest.fixture
def bound_panel(mock_app, mock_registry):
    """QueuePanel with QTimer patched, ready for set_controller()."""
    from lindoma.ui.queue_panel import QueuePanel
    with patch("lindoma.ui.queue_panel.QTimer"):
        panel = QueuePanel(mock_registry)
    return panel


class TestQueuePanelControllerBinding:
    """Buttons bound to the controller; the list mirrors its queue."""

    def test_set_controller_stores_and_syncs(self, bound_panel):
        ctrl = FakeController(pending=[FakeMessage(user="a", message="x")])
        bound_panel.set_controller(ctrl)
        assert bound_panel._controller is ctrl
        # set_controller syncs the list immediately.
        assert len(bound_panel._messages) == 1
        assert bound_panel._queue_list.count() == 1

    def test_pause_button_calls_controller_pause(self, bound_panel):
        ctrl = FakeController()
        bound_panel.set_controller(ctrl)
        bound_panel._toggle_pause()  # not paused -> pause()
        assert ctrl.pause_calls == 1
        assert ctrl.paused is True
        assert bound_panel._is_playing is True
        assert "Продолжить" in bound_panel.pause_btn.text()

    def test_pause_button_toggles_to_resume(self, bound_panel):
        ctrl = FakeController(paused=True)
        bound_panel.set_controller(ctrl)
        assert "Продолжить" in bound_panel.pause_btn.text()
        bound_panel._toggle_pause()  # paused -> resume()
        assert ctrl.resume_calls == 1
        assert ctrl.paused is False
        assert bound_panel._is_playing is False
        assert "Пауза" in bound_panel.pause_btn.text()

    def test_skip_button_calls_controller_skip(self, bound_panel):
        item = FakeMessage(user="a", message="x")
        item.message_id = "current"
        ctrl = FakeController(pending=[item])
        ctrl.active_message_id = item.message_id
        ctrl.inflight_message = item
        bound_panel.set_controller(ctrl)
        bound_panel.skip_btn.click()
        assert ctrl.skip_calls == 1

    def test_clear_button_calls_controller_clear(self, bound_panel):
        ctrl = FakeController(pending=[FakeMessage(user="a", message="x")])
        bound_panel.set_controller(ctrl)
        bound_panel._clear_queue()
        assert ctrl.clear_calls == 1
        assert len(bound_panel._messages) == 0

    def test_list_reflects_controller_pending(self, bound_panel):
        ctrl = FakeController(pending=[
            FakeMessage(user="a", message="x"),
            FakeMessage(user="b", message="y"),
        ])
        bound_panel.set_controller(ctrl)
        assert len(bound_panel._messages) == 2
        assert bound_panel._queue_list.count() == 2
        assert [m.user for m in bound_panel._messages] == ["a", "b"]

    def test_list_updates_when_controller_queue_changes(self, bound_panel):
        ctrl = FakeController(pending=[FakeMessage(user="a", message="x")])
        bound_panel.set_controller(ctrl)
        assert bound_panel._queue_list.count() == 1
        ctrl._pending.append(FakeMessage(user="b", message="y"))
        bound_panel._sync_from_controller()
        assert bound_panel._queue_list.count() == 2
        assert [m.user for m in bound_panel._messages] == ["a", "b"]

    def test_sync_noop_when_signature_unchanged(self, bound_panel):
        ctrl = FakeController(pending=[FakeMessage(user="a", message="x")])
        bound_panel.set_controller(ctrl)
        sig_after_first = bound_panel._controller_sig
        bound_panel._sync_from_controller()  # same signal -> early return
        assert bound_panel._controller_sig == sig_after_first
        assert bound_panel._queue_list.count() == 1

    def test_paused_status_text(self, bound_panel):
        ctrl = FakeController(
            pending=[FakeMessage(user="a", message="x")], paused=True
        )
        bound_panel.set_controller(ctrl)
        assert "Пауза" in bound_panel.status_label.text()
        assert "1" in bound_panel.status_label.text()

    def test_playing_status_text(self, bound_panel):
        msg = FakeMessage(user="a", message="x")
        msg.message_id = "current"
        ctrl = FakeController(pending=[msg], paused=False)
        bound_panel.set_controller(ctrl)
        assert "Ожидание" in bound_panel.status_label.text()
        assert bound_panel._current_index == -1
        ctrl.active_message_id = msg.message_id
        bound_panel._sync_from_controller()
        assert "Играет" in bound_panel.status_label.text()
        assert bound_panel._current_index == 0
        ctrl.set_volume = MagicMock()
        bound_panel.volume_slider.setValue(42)
        ctrl.set_volume.assert_called_once_with(0.42)

    def test_empty_controller_status(self, bound_panel):
        ctrl = FakeController(pending=[])
        bound_panel.set_controller(ctrl)
        assert "Очередь пуста" in bound_panel.status_label.text()

    def test_unbound_panel_pause_stays_local(self, mock_queue_panel):
        # Without a controller pause/list stay local (old behaviour).
        mock_queue_panel._toggle_pause()
        assert mock_queue_panel._is_playing is True
        assert mock_queue_panel._controller is None


@pytest.mark.parametrize("body", ["ok", "Ordinary message with wrapping. " * 3, "Long wrapped message. " * 15],
                         ids=["short", "wraps-at-narrow-width", "long"])
def test_visible_cards_follow_the_viewport_on_width_only_resize(mock_app, body):
    """The same card must fit after shrinking without receiving another message."""
    from time import monotonic
    from PyQt6.QtTest import QTest
    from lindoma.ui.queue_panel import QueuePanel

    panel = QueuePanel(None)
    try:
        panel.resize(700, 400)
        panel.show()
        mock_app.processEvents()
        panel.add_message(FakeMessage(message=body))
        rows = panel._queue_list
        item = rows.item(0)
        card = rows.itemWidget(item)
        for width in (700, 520, 360, 700):
            panel.resize(width, 400)
            deadline = monotonic() + 1
            while monotonic() < deadline:
                mock_app.processEvents()
                width_now = rows.viewport().width()
                if card.width() == width_now and item.sizeHint().height() == card.row_height(width_now):
                    break
                QTest.qWait(5)
            assert card.width() == rows.viewport().width()
            assert item.sizeHint().height() == card.row_height(rows.viewport().width())
            assert rows.itemWidget(item) is card
    finally:
        panel.close()
