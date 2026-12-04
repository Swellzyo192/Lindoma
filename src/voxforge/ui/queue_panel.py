"""QueuePanel — message queue UI with card-style items."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QSlider,
    QWidget as QtWidget,
)
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QFont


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
        
        badge = QLabel(self._msg.platform.upper())
        badge.setStyleSheet(f"""
            background-color: {platform_color}33;
            border: 1px solid {platform_color}66;
            border-radius: 4px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 600;
            color: {platform_color};
        """)
        layout.addWidget(badge)

        # User badge
        user_badge = QLabel(self._msg.user)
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
        layout.addWidget(status)

        # Message text
        msg_label = QLabel(self._msg.message)
        msg_label.setStyleSheet("font-size: 13px; color: #c0c0c0;")
        msg_label.setWordWrap(True)
        msg_label.setMaximumWidth(400)
        layout.addWidget(msg_label)

        layout.addStretch()


# ============================================
# QueuePanel Widget
# ============================================

class QueuePanel(QWidget):
    """Message queue display with playback controls."""

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self._messages: list = []
        self._is_playing = False
        self._current_index = 0
        self._volume = 1.0
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        
        self.status_label = QLabel("Очередь пуста")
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
        
        # Highlight current item
        if self._current_index < len(self._messages):
            current_item = self._queue_list.item(self._current_index)
            if current_item:
                current_widget = self._queue_list.itemWidget(current_item)
                if hasattr(current_widget, 'setStyleSheet'):
                    current_widget.setStyleSheet("""
                        background-color: #0078d422;
                        border-left: 3px solid #0078d4;
                    """)

    def _toggle_pause(self):
        self._is_playing = not self._is_playing
        self.pause_btn.setText("▶ Играть" if self._is_playing else "⏸ Пауза")
        self._update_status()

    def _skip_message(self):
        if self._messages:
            self._messages.pop(0)
            self._current_index = 0
            self._render_queue()
            self._update_status()

    def _clear_queue(self):
        self._messages.clear()
        self._current_index = 0
        self._render_queue()
        self._update_status()

    def _set_volume(self, value):
        self._volume = value / 100.0

    def _update_status(self):
        if not self._messages:
            self.status_label.setText("Очередь пуста")
        elif self._is_playing:
            self.status_label.setText(f"Пауза ({len(self._messages)} в очереди)")
        else:
            self.status_label.setText(f"Играет ({len(self._messages)} в очереди)")
