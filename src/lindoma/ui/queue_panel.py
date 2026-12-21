"""QueuePanel — message queue UI with card-style items and smooth animations."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QSlider,
    QWidget as QtWidget,
)
from PyQt6.QtCore import Qt, QSize, QTimer, QPropertyAnimation, QEasingCurve, QVariant
from PyQt6.QtGui import QFont

from lindoma.ui.safe_text import plain


# ============================================
# Queue Item Card
# ============================================

class QueueCard(QtWidget):
    """A single queue item card with platform badge and status."""

    def __init__(self, message: object, is_current: bool = False, parent=None):
        super().__init__(parent)
        self._msg = message
        self._is_current = is_current
        self.setFixedHeight(44)
        self._setup_ui()
        self._apply_style()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(10)

        # Platform badge
        colors = {
            "twitch": "#6441a5",
            "youtube": "#ff0000",
            "kick": "#53fc18",
        }
        platform_color = colors.get(self._msg.platform, "#808080")

        badge = plain(QLabel(self._msg.platform.upper()))
        self._badge_style = f"""
            background-color: {platform_color}33;
            border: 1px solid {platform_color}66;
            border-radius: 4px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 600;
            color: {platform_color};
        """
        badge.setStyleSheet(self._badge_style)
        layout.addWidget(badge)

        # User badge
        user_badge = plain(QLabel(self._msg.user))
        user_badge.setStyleSheet("font-size: 13px; font-weight: 600; color: #ffffff;")
        layout.addWidget(user_badge)

        # Status icon
        status = QLabel("⏳")
        status.setStyleSheet("font-size: 14px;")
        if self._msg.is_subscriber:
            status.setText("★")
            status.setStyleSheet("font-size: 12px; color: #f39c12;")
        elif self._msg.is_vip:
            status.setText("♦")
            status.setStyleSheet("font-size: 12px; color: #e74c3c;")
        elif self._msg.is_mod:
            status.setText("◆")
            status.setStyleSheet("font-size: 12px; color: #2ecc71;")
        self._status_icon = status
        layout.addWidget(status)

        # Message text
        msg_label = plain(QLabel(self._msg.message))
        msg_label.setStyleSheet("font-size: 13px; color: #c0c0c0;")
        msg_label.setWordWrap(True)
        msg_label.setMaximumWidth(400)
        layout.addWidget(msg_label)

        layout.addStretch()

    def _apply_style(self):
        """Apply current state styling."""
        if self._is_current:
            self.setStyleSheet("""
                background-color: #0078d422;
                border-left: 3px solid #0078d4;
            """)
            if hasattr(self, '_status_icon'):
                self._status_icon.setText("▶")
                self._status_icon.setStyleSheet("font-size: 14px; color: #0078d4; animation: pulse 1.5s infinite;")
        else:
            self.setStyleSheet("")
            if hasattr(self, '_status_icon'):
                self._status_icon.setText("⏳")
                self._status_icon.setStyleSheet("font-size: 14px;")

    def set_current(self, current: bool):
        """Toggle current-playing state."""
        self._is_current = current
        self._apply_style()
        # Animate the change
        anim = QPropertyAnimation(self, b"windowOpacity")
        anim.setDuration(200)
        anim.setStartValue(0.7 if current else 1.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        anim.start()


# ============================================
# QueuePanel Widget
# ============================================

class QueuePanel(QWidget):
    """Message queue display with playback controls."""

    def __init__(self, registry, controller=None):
        super().__init__()
        self._registry = registry
        self._messages: list = []
        self._is_playing = False
        self._current_index = 0
        self._volume = 1.0
        # SimpleModeController (slice 1): when bound, pause/resume/skip
        # act on the real worker, and the list mirrors its queue.
        self._controller = controller
        self._controller_timer = None
        self._controller_sig = None
        self._setup_ui()
        if controller is not None:
            self._start_controller_sync()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        
        self.status_label = plain(QLabel("Очередь пуста"))
        self.status_label.setStyleSheet("""
            color: #a0a0a0;
            font-size: 13px;
        """)
        header.addWidget(self.status_label)
        header.addStretch()
        layout.addLayout(header)

        # Queue list
        self._queue_list = QListWidget(self)
        self._queue_list.setObjectName("queue-list")
        self._queue_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._queue_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        layout.addWidget(self._queue_list)

        # Controls row
        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.setContentsMargins(0, 8, 0, 0)
        
        self.pause_btn = QPushButton("⏸ Пауза")
        self.pause_btn.setObjectName("control-btn")
        self.pause_btn.clicked.connect(self._toggle_pause)
        
        self.skip_btn = QPushButton("⏭ Пропустить")
        self.skip_btn.setObjectName("control-btn")
        self.skip_btn.clicked.connect(self._skip_message)
        
        self.clear_btn = QPushButton("✕ Очистить")
        self.clear_btn.setObjectName("control-btn")
        self.clear_btn.clicked.connect(self._clear_queue)
        
        controls.addWidget(self.pause_btn)
        controls.addWidget(self.skip_btn)
        controls.addWidget(self.clear_btn)
        layout.addLayout(controls)

        # Volume slider
        vol_layout = QHBoxLayout()
        vol_layout.setSpacing(10)
        vol_layout.setContentsMargins(0, 12, 0, 0)
        
        vol_label = QLabel("Громкость:")
        vol_label.setStyleSheet("color: #a0a0a0; font-size: 13px;")
        
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setObjectName("volume-slider")
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.valueChanged.connect(self._set_volume)
        
        vol_layout.addWidget(vol_label)
        vol_layout.addWidget(self.volume_slider)
        layout.addLayout(vol_layout)

    def add_message(self, message):
        """Add a message to the queue with card widget."""
        self._messages.append(message)
        self._render_queue()
        # Animate new card
        QTimer.singleShot(50, lambda idx=len(self._messages)-1: self._animate_card_in(idx))

    def _animate_card_in(self, index):
        """Fade-in a newly added card."""
        item = self._queue_list.item(index)
        if item:
            widget = self._queue_list.itemWidget(item)
            if widget and hasattr(widget, 'setWindowOpacity'):
                widget.setWindowOpacity(0.0)
                anim = QPropertyAnimation(widget, b"windowOpacity")
                anim.setDuration(300)
                anim.setStartValue(0.0)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutQuad)
                anim.start()
        # Scroll to bottom to show new item
        self._queue_list.scrollToBottom()
        self._queue_list.update()

    def _render_queue(self):
        """Re-render the entire queue list with cards."""
        self._queue_list.clear()

        if not self._messages:
            empty = QLabel("Очередь пуста")
            empty.setStyleSheet("""
                font-size: 13px;
                color: #808080;
                padding: 16px;
                text-align: center;
            """)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            item = QListWidgetItem(self._queue_list)
            item.setSizeHint(QSize(0, 40))
            self._queue_list.addItem(item)
            self._queue_list.setItemWidget(item, empty)
            return

        for i, msg in enumerate(self._messages):
            card = QueueCard(msg, is_current=(i == self._current_index))
            item = QListWidgetItem(self._queue_list)
            item.setSizeHint(QSize(0, 44))
            self._queue_list.addItem(item)
            self._queue_list.setItemWidget(item, card)

    # -- Controller binding (slice 1) ----------------------------------------

    def set_controls_enabled(self, enabled: bool) -> None:
        for control in (self.pause_btn, self.skip_btn, self.clear_btn, self.volume_slider):
            control.setEnabled(enabled)

    def set_controller(self, controller):
        """Bind a SimpleModeController: the buttons act on the worker,
        the list shows its queue of pending messages."""
        self._controller = controller
        self._controller_sig = None
        self._start_controller_sync()
        self._sync_from_controller()

    def _start_controller_sync(self):
        if self._controller_timer is None:
            self._controller_timer = QTimer(self)
            self._controller_timer.setInterval(500)
            self._controller_timer.timeout.connect(self._sync_from_controller)
        if not self._controller_timer.isActive():
            self._controller_timer.start()

    def _sync_from_controller(self):
        """Mirror the controller queue and pause state into the list."""
        if self._controller is None:
            return
        pending = list(self._controller.pending_messages)
        paused = bool(self._controller.paused)
        active_id = getattr(self._controller, "active_message_id", None)
        volume = getattr(self._controller, "volume", self._volume)
        if isinstance(volume, (float, int)):
            self._volume = volume
            previous = self.volume_slider.blockSignals(True)
            try:
                self.volume_slider.setValue(round(volume * 100))
            finally:
                self.volume_slider.blockSignals(previous)
        sig = ([(getattr(m, "message_id", ""), m.user, m.message) for m in pending], paused, active_id)
        if sig == self._controller_sig:
            return
        self._controller_sig = sig
        self._messages = pending
        self._current_index = next((i for i, msg in enumerate(pending)
                                    if active_id and getattr(msg, 'message_id', None) == active_id), -1)
        self._is_playing = paused
        self.pause_btn.setText("▶ Играть" if paused else "⏸ Пауза")
        self._render_queue()
        self._update_status()

    def _toggle_pause(self):
        if self._controller is not None:
            if self._controller.paused:
                self._controller.resume()
                self._is_playing = False
                self.pause_btn.setText("⏸ Пауза")
            else:
                self._controller.pause()
                self._is_playing = True
                self.pause_btn.setText("▶ Играть")
            self._update_status()
            return
        self._is_playing = not self._is_playing
        self.pause_btn.setText("▶ Играть" if self._is_playing else "⏸ Пауза")
        self._update_status()

    def _skip_message(self):
        if self._controller is not None:
            # Skip drops the next message in the worker queue, leaving the current one alone.
            self._controller.skip()
            self._sync_from_controller()
            return
        if self._messages:
            self._messages.pop(0)
            self._current_index = 0
            self._render_queue()
            self._update_status()

    def _clear_queue(self):
        if self._controller is not None:
            self._controller.clear()
        self._messages.clear()
        self._current_index = 0
        self._render_queue()
        self._update_status()

    def _set_volume(self, value):
        self._volume = value / 100.0
        if self._controller is not None:
            self._controller.set_volume(self._volume)

    def _update_status(self):
        if not self._messages:
            self.status_label.setText("Очередь пуста")
        elif self._is_playing:
            self.status_label.setText(f"Пауза ({len(self._messages)} в очереди)")
        elif self._controller is not None and self._current_index < 0:
            self.status_label.setText(f"Ожидание ({len(self._messages)} в очереди)")
        else:
            self.status_label.setText(f"Играет ({len(self._messages)} в очереди)")
