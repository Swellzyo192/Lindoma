"""VoicePicker — searchable, filterable voice library GUI widget."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QLineEdit, QComboBox, QSpinBox, QLabel, QPushButton, QFrame, QScrollArea,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QColor


class VoicePicker(QWidget):
    """Main voice picker with search, filters, and preview."""

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self._current_voice_id = None
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Search bar
        search = QLineEdit(self)
        search.setObjectName("search-input")
        search.setPlaceholderText("Поиск голосов...")
        search.textChanged.connect(self._filter_voices)
        layout.addWidget(search)

        # Filters row
        filter_layout = QHBoxLayout()
        filter_layout.setSpacing(8)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        
        lang_label = QLabel("Язык:")
        lang_label.setStyleSheet("color: #a0a0a0; font-size: 13px;")
        self.lang_combo = QComboBox()
        self.lang_combo.setObjectName("filter-combo")
        self.lang_combo.addItems(["Все"] + self._registry.languages)
        self.lang_combo.currentTextChanged.connect(self._filter_voices)
        
        source_label = QLabel("Движок:")
        source_label.setStyleSheet("color: #a0a0a0; font-size: 13px;")
        self.source_combo = QComboBox()
        self.source_combo.setObjectName("filter-combo")
        self.source_combo.addItems(["Все"])
        for src in self._registry.available_sources:
            self.source_combo.addItem(src.value)
        self.source_combo.currentTextChanged.connect(self._filter_voices)

        sort_label = QLabel("Сортировка:")
        sort_label.setStyleSheet("color: #a0a0a0; font-size: 13px;")
        self.sort_combo = QComboBox()
        self.sort_combo.setObjectName("filter-combo")
        self.sort_combo.addItems(["Популярность", "Рейтинг", "Имя"])
        self.sort_combo.currentTextChanged.connect(self._filter_voices)

        filter_layout.addWidget(lang_label)
        filter_layout.addWidget(self.lang_combo)
        filter_layout.addWidget(source_label)
        filter_layout.addWidget(self.source_combo)
        filter_layout.addWidget(sort_label)
        filter_layout.addWidget(self.sort_combo)
        filter_layout.addStretch()
        layout.addLayout(filter_layout)
        layout.addSpacing(4)

        # Voice list
        self._list_widget = QListWidget(self)
        self._list_widget.setObjectName("voice-list")
        self._list_widget.itemDoubleClicked.connect(self._select_voice)
        layout.addWidget(self._list_widget, 1)

        # Preview controls
        preview_layout = QHBoxLayout()
        preview_layout.setSpacing(8)
        preview_layout.setContentsMargins(0, 8, 0, 0)
        
        self.preview_btn = QPushButton("▶ Предпрослушать")
        self.preview_btn.setObjectName("accent-btn")
        self.preview_btn.clicked.connect(self._play_preview)
        
        speed_label = QLabel("Скорость:")
        speed_label.setStyleSheet("color: #a0a0a0; font-size: 13px;")
        self.preview_speed = QSpinBox()
        self.preview_speed.setObjectName("speed-spin")
        self.preview_speed.setRange(0.5, 2.0)
        self.preview_speed.setValue(1.0)
        self.preview_speed.setSuffix("x")
        self.preview_speed.setFixedWidth(80)
        
        preview_layout.addWidget(self.preview_btn)
        preview_layout.addWidget(speed_label)
        preview_layout.addWidget(self.preview_speed)
        preview_layout.addStretch()
        layout.addLayout(preview_layout)

    def _filter_voices(self):
        """Apply current filters and update list."""
        from voxforge.voices.model import VoiceFilter
        
        lang = self.lang_combo.currentText()
        source = self.source_combo.currentText()
        sort = self.sort_combo.currentText()
        search = self.sender().text() if self.sender() == self.findChild(QLineEdit) else ""

        filter_ = VoiceFilter(
            language=lang if lang != "Все" else None,
            source=source if source != "Все" else None,
            query=search or None,
            sort={
                "Популярность": "popularity",
                "Рейтинг": "rating",
                "Имя": "name",
            }.get(sort, "popularity"),
        )

        voices = self._registry.filter_voices(filter_)
        self._list_widget.clear()

        for voice in voices:
            item = QListWidgetItem(self._list_widget)
            item.setText(voice.name)
            item.setData(Qt.ItemDataRole.UserRole, voice.id)
            item.setToolTip(f"{voice.language_name} • {voice.source.value} • {voice.quality.value}")
            self._list_widget.addItem(item)

    def _select_voice(self, item):
        """Handle voice selection."""
        self._current_voice_id = item.data(Qt.ItemDataRole.UserRole)
        self.selectionChanged.emit(self._current_voice_id)

    def _play_preview(self):
        """Play 3-second preview of selected voice."""
        if not self._current_voice_id:
            return
        
        preview = self._registry.get_voice_by_id(self._current_voice_id)
        if not preview:
            return

        sample = "Привет! Это тестовый предпрослушивание голоса."
        try:
            result = self._registry.engines[preview.source.value].preview(
                self._current_voice_id, sample
            )
            # Play audio (simplified — in real app use sounddevice)
            import wave
            import struct
            # For now, just log
            print(f"Preview: {result.voice_id}, {len(result.audio_data)} bytes")
        except Exception as e:
            print(f"Preview error: {e}")

    # Signal-like attributes for Qt compatibility
    selectionChanged = lambda self, vid: None  # type: ignore
