"""QueuePanel — message queue UI with pause/skip/clear controls."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QFrame, QSlider,
)
from PyQt6.QtCore import Qt


class QueuePanel(QWidget):
    """Message queue display with playback controls."""

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self._messages = []  # [ChatMessage, ...]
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
        """Add a message to the queue."""
        self._messages.append(message)
        
        item = QListWidgetItem(self._queue_list)
        badge = ""
        if message.is_subscriber:
            badge = "[S] "
        elif message.is_vip:
            badge = "[V] "
        elif message.is_mod:
            badge = "[M] "
        
        display = f"{badge}{message.user}: {message.message[:50]}"
        if len(message.message) > 50:
            display += "..."
        item.setText(display)
        
        # Color code by platform
        colors = {
            "twitch": "#6441a5",
            "youtube": "#ff0000",
            "kick": "#53fc18",
        }
        color = colors.get(message.platform, "#888")
        item.setForeground(QColor(color))
        
        self._queue_list.addItem(item)
        self._update_status()

    def _toggle_pause(self):
        self._is_playing = not self._is_playing
        self.pause_btn.setText("▶ Играть" if self._is_playing else "⏸ Пауза")
        self._update_status()

    def _skip_message(self):
        """Skip current message in queue."""
        if self._messages:
            self._messages.pop(0)
            self._current_index = 0
            self._queue_list.clear()
            for msg in self._messages:
                item = QListWidgetItem(self._queue_list)
                badge = ""
                if msg.is_subscriber:
                    badge = "[S] "
                elif msg.is_vip:
                    badge = "[V] "
                elif msg.is_mod:
                    badge = "[M] "
                display = f"{badge}{msg.user}: {msg.message[:50]}"
                if len(msg.message) > 50:
                    display += "..."
                item.setText(display)
                self._queue_list.addItem(item)
            self._update_status()

    def _clear_queue(self):
        self._messages.clear()
        self._queue_list.clear()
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
