"""MainWindow — primary app window with all panels."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QMainWindow, QTabWidget, QVBoxLayout, QWidget, QHBoxLayout,
    QPushButton, QLabel, QStatusBar, QFrame, QSplitter,
)
from PyQt6.QtCore import Qt

from voxforge.ui.voice_picker import VoicePicker
from voxforge.ui.queue_panel import QueuePanel


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self.setWindowTitle("VoxForge — Multi-Engine Chat TTS")
        self.resize(900, 700)
        self._setup_ui()

    def _setup_ui(self):
        # Central widget with tabs
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # Header
        header = QHBoxLayout()
        title = QLabel("VoxForge")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        header.addWidget(title)
        
        self.status_label = QLabel("Готов к работе")
        header.addWidget(self.status_label, 1)
        layout.addLayout(header)

        # Main splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left panel: voice picker
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_title = QLabel("🎙 Библиотека голосов")
        left_title.setStyleSheet("font-weight: bold; padding: 8px;")
        left_layout.addWidget(left_title)
        
        self.voice_picker = VoicePicker(self._registry)
        left_layout.addWidget(self.voice_picker)
        splitter.addWidget(left)

        # Right panel: queue
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_title = QLabel("📋 Очередь озвучки")
        right_title.setStyleSheet("font-weight: bold; padding: 8px;")
        right_layout.addWidget(right_title)
        
        self.queue_panel = QueuePanel(self._registry)
        right_layout.addWidget(self.queue_panel)
        splitter.addWidget(right)

        splitter.setSizes([400, 500])
        layout.addWidget(splitter)

        # Bottom status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Подключите чат → выберите голос → нажмите Старт")

    def add_chat_message(self, message):
        """Add a message from chat to the queue."""
        self.queue_panel.add_message(message)
        self.status_label.setText(f"Новое сообщение от {message.user}")

    def set_status(self, message: str, color: str = ""):
        self.status_label.setText(message)
        if color:
            self.status_label.setStyleSheet(f"color: {color};")
