"""VoicePicker — searchable, filterable voice library GUI with cards."""

from __future__ import annotations

import os

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QLabel, QPushButton,
    QWidget as QtWidget,
)
from PyQt6.QtCore import Qt, QSize, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QColor

from lindoma.core import audio_devices
from lindoma.ui.safe_text import plain
from lindoma.voices.registry import VoiceRegistry


# ============================================
# Voice Card Widget
# ============================================

class VoiceCard(QtWidget):
    """A single voice card displayed in the list."""

    def __init__(self, voice, parent=None):
        super().__init__(parent)
        self._voice = voice
        self._selected = False
        self._hovered = False
        self.setFixedHeight(56)
        self._setup_ui()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        # Voice icon / avatar
        self._icon_label = QLabel()
        self._icon_label.setFixedSize(36, 36)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        # Icon color based on engine
        icon_colors = {
            "edge": "#0078d4",
            "piper": "#2ecc71",
            "kokoro": "#e74c3c",
            "azure": "#9b59b6",
            "elevenlabs": "#f39c12",
        }
        color = icon_colors.get(self._voice.source.value, "#808080")
        self._icon_color = color
        self._update_icon_style()
        layout.addWidget(self._icon_label)

        # Voice info
        info_layout = QVBoxLayout()
        info_layout.setSpacing(2)

        name_label = plain(QLabel(self._voice.name))
        name_label.setObjectName("voice-name")
        name_label.setStyleSheet("""
            font-size: 14px;
            font-weight: 600;
            color: #ffffff;
        """)
        info_layout.addWidget(name_label)

        # Metadata row (language + engine badges)
        meta_layout = QHBoxLayout()
        meta_layout.setSpacing(6)

        # Language badge
        lang_badge = plain(QLabel(self._voice.language_name))
        lang_badge.setObjectName("lang-badge")
        lang_badge.setStyleSheet("""
            background-color: #2a2a2a;
            border: 1px solid #3a3a3a;
            border-radius: 4px;
            padding: 2px 8px;
            font-size: 11px;
            color: #a0a0a0;
        """)
        meta_layout.addWidget(lang_badge)

        # Engine badge
        source_badge = plain(QLabel(self._voice.source.value.upper()))
        source_badge.setObjectName("engine-badge")
        source_colors = {
            "EDGE": "#0078d4",
            "PIPER": "#2ecc71",
            "KOKORO": "#e74c3c",
            "AZURE": "#9b59b6",
            "ELEVENLABS": "#f39c12",
        }
        badge_color = source_colors.get(self._voice.source.value.upper(), "#808080")
        self._badge_color = badge_color
        source_badge.setStyleSheet(f"""
            background-color: {badge_color}22;
            border: 1px solid {badge_color}55;
            border-radius: 4px;
            padding: 2px 8px;
            font-size: 11px;
            font-weight: 600;
            color: {badge_color};
        """)
        meta_layout.addWidget(source_badge)

        # Quality badge
        quality_badge = plain(QLabel(self._voice.quality.value))
        quality_badge.setObjectName("quality-badge")
        quality_badge.setStyleSheet("background-color: #2a2a2a; border: 1px solid #3a3a3a; border-radius: 4px; padding: 2px 8px; font-size: 11px; color: #808080;")
        meta_layout.addWidget(quality_badge)

        # Local/Cloud indicator
        indicator = QLabel("☁" if self._voice.is_cloud else "⬇")
        indicator.setObjectName("cloud-indicator")
        indicator.setStyleSheet("font-size: 12px; color: #808080;")
        meta_layout.addWidget(indicator)
        meta_layout.addStretch()
        info_layout.addLayout(meta_layout)

        layout.addLayout(info_layout)
        layout.addStretch()

        # Selection indicator
        select_icon = QLabel("◇")
        select_icon.setObjectName("select-icon")
        select_icon.setStyleSheet("""
            font-size: 16px;
            color: #4a4a4a;
        """)
        layout.addWidget(select_icon)
        self._select_icon = select_icon

    def _update_icon_style(self):
        """Update the icon avatar style."""
        color = self._icon_color
        if self._hovered and not self._selected:
            glow = "4px"
        else:
            glow = "2px"
        self._icon_label.setStyleSheet(f"""
            background-color: {color}33;
            border: {glow} solid {color}66;
            border-radius: 18px;
        """)

    def set_selected(self, selected: bool):
        self._selected = selected
        if selected:
            self.setStyleSheet(f"""
                background-color: #0078d418;
                border-left: 3px solid #0078d4;
            """)
            self._select_icon.setText("◆")
            self._select_icon.setStyleSheet("font-size: 16px; color: #0078d4;")
            self._update_icon_style()
        else:
            self.setStyleSheet("")
            self._select_icon.setText("◇")
            self._select_icon.setStyleSheet("font-size: 16px; color: #4a4a4a;")
            self._update_icon_style()

    def enterEvent(self, event):
        self._hovered = True
        self._update_icon_style()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._update_icon_style()
        super().leaveEvent(event)


# ============================================
# VoicePicker Widget
# ============================================

class _PreviewWorker(QThread):
    """M5: runs engine.speak + playback off the GUI thread."""

    finished_ok = pyqtSignal()

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            self._fn()
        finally:
            self.finished_ok.emit()


class VoicePicker(QWidget):
    """Main voice picker with search, filters, and card list."""

    selectionChanged = pyqtSignal(str)

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self._current_voice_id = None
        self._setup_ui()
        if isinstance(registry, VoiceRegistry) and os.environ.get(
            "LINDOMA_EDGE_CATALOG_REFRESH", "1"
        ) != "0":
            # Use a normal Python daemon thread for I/O; no widget owns
            # a running QThread. Only this GUI timer updates widgets.
            self._edge_refresh_done = registry.start_edge_refresh()
            self._catalog_timer = QTimer(self)
            self._catalog_timer.timeout.connect(self._apply_edge_refresh)
            self._catalog_timer.start(150)

    def _apply_edge_refresh(self):
        if not self._edge_refresh_done.is_set():
            return
        self._catalog_timer.stop()
        if not self._registry.edge_catalog_refreshed:
            return
        for combo, options in (
            (self.lang_combo, self._registry.languages),
            (self.source_combo, [source.value for source in self._registry.available_sources]),
        ):
            previous = combo.currentText()
            blocked = combo.blockSignals(True)
            combo.clear()
            combo.addItems(["Все", *options])
            combo.setCurrentText(previous)
            combo.blockSignals(blocked)
        self._filter_voices()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Search bar — kept as an explicit reference so _filter_voices()
        # never has to walk the child tree with findChild().
        self._search_edit = QLineEdit(self)
        self._search_edit.setObjectName("search-input")
        self._search_edit.setPlaceholderText("Поиск голосов...")
        self._search_edit.textChanged.connect(self._filter_voices)
        layout.addWidget(self._search_edit)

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

        # Voice list with card widgets
        self._list_widget = QListWidget(self)
        self._list_widget.setObjectName("voice-list")
        self._list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._list_widget.setEditTriggers(QListWidget.EditTrigger.NoEditTriggers)
        self._list_widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list_widget.itemClicked.connect(self._select_voice)
        self._list_widget.setStyleSheet("""
            QListWidget::item:hover {
                background-color: #2a2a2a;
            }
            QListWidget::item:selected {
                background-color: #0078d433;
            }
        """)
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
        self.preview_speed = QDoubleSpinBox()
        self.preview_speed.setObjectName("speed-spin")
        self.preview_speed.setRange(0.5, 2.0)
        self.preview_speed.setValue(1.0)
        self.preview_speed.setSuffix("x")
        self.preview_speed.setDecimals(1)
        self.preview_speed.setSingleStep(0.1)
        self.preview_speed.setFixedWidth(80)
        
        preview_layout.addWidget(self.preview_btn)
        preview_layout.addWidget(speed_label)
        preview_layout.addWidget(self.preview_speed)
        preview_layout.addStretch()
        layout.addLayout(preview_layout)

        # Initial population so the list is not empty on start
        self._filter_voices()

    def _filter_voices(self):
        """Apply current filters and update card list."""
        from lindoma.voices.model import VoiceFilter
        
        lang = self.lang_combo.currentText()
        source = self.source_combo.currentText()
        sort = self.sort_combo.currentText()
        search = self._search_edit.text()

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
            card = VoiceCard(voice)
            item = QListWidgetItem(self._list_widget)
            item.setData(Qt.ItemDataRole.UserRole, voice.id)
            item.setSizeHint(QSize(0, 56))
            self._list_widget.addItem(item)
            self._list_widget.setItemWidget(item, card)
            if voice.id == self._current_voice_id:
                self._list_widget.setCurrentItem(item)
                card.set_selected(True)

        # Update empty state
        if not voices:
            empty_label = QLabel("Голоса не найдены")
            empty_label.setStyleSheet("""
                font-size: 13px;
                color: #808080;
                padding: 20px;
                text-align: center;
            """)
            empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            item = QListWidgetItem(self._list_widget)
            item.setSizeHint(QSize(0, 40))
            self._list_widget.addItem(item)
            self._list_widget.setItemWidget(item, empty_label)

    def _select_voice(self, item):
        """Handle voice selection."""
        voice_id = item.data(Qt.ItemDataRole.UserRole)
        if voice_id is None:
            return
        self._current_voice_id = voice_id
        
        # Update selection visual
        for i in range(self._list_widget.count()):
            widget = self._list_widget.itemWidget(self._list_widget.item(i))
            if widget and hasattr(widget, 'set_selected'):
                widget.set_selected(False)
        
        card = self._list_widget.itemWidget(item)
        if card is not None:
            card.set_selected(True)
        
        self.selectionChanged.emit(self._current_voice_id)

    def _play_preview(self):
        """Synthesize + play a preview in a QThread (M5): the GUI never blocks
        on a slow network — same pattern as the voice-download worker."""
        if not self._current_voice_id:
            return

        voice = self._registry.get_voice_by_id(self._current_voice_id)
        if not voice:
            return

        engine = self._registry.engines.get(voice.source.value)
        if engine is None:
            engine = self._registry.engines.get(voice.source)
        if engine is None:
            return

        sample = "Привет! Это тестовое прослушивание голоса."
        speed = self.preview_speed.value()
        voice_id = self._current_voice_id

        def _run():
            try:
                audio = engine.speak(sample, voice_id, speed=speed)
                self._play_wav(audio, device=audio_devices.resolve_playback_device())
            except Exception as exc:
                print(f"Preview error: {exc}")

        worker = _PreviewWorker(_run)
        worker.finished_ok.connect(self._preview_done)
        self._preview_worker = worker  # keep a ref: QThread is GC-able otherwise
        self.preview_btn.setEnabled(False)
        worker.start()

    def _preview_done(self):
        self.preview_btn.setEnabled(True)

    @staticmethod
    def _play_wav(audio: bytes, device: str | int | None = None):
        """Play WAV bytes on ``device`` (None = system default); blocks until done."""
        import io

        import soundfile as sf
        import sounddevice as sd

        data, rate = sf.read(io.BytesIO(audio))
        sd.play(data, rate, device=device)
        sd.wait()
