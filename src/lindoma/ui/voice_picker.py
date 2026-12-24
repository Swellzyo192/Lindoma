"""VoicePicker — searchable, filterable voice library GUI with cards."""

from __future__ import annotations

import os
from threading import Thread
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtWidgets import QWidget as QtWidget

from lindoma.ui.languages import language_label, language_options
from lindoma.ui.safe_text import plain
from lindoma.voices.registry import VoiceRegistry

if TYPE_CHECKING:
    from lindoma.voices.model import Voice, VoiceFilter

# ============================================
# Voice Card Widget
# ============================================


def _availability(voice):
    if voice.source.value in ("piper", "kokoro", "silero"):
        return ("✓", "Установлен") if voice.is_local else ("↓", "Требуется установка")
    return "☁", "Облачный голос"


def _search_text(voice: Voice) -> str:
    names = (voice.id, voice.name, voice.language_name, language_label(voice.language))
    return " ".join((*names, *voice.tags)).casefold()


def _accessible_text(voice: Voice) -> str:
    status = _availability(voice)[1]
    return f"{voice.name}, {language_label(voice.language)}, {voice.source.value}, {status}"


class VoiceCard(QtWidget):
    """A single voice card displayed in the list."""

    def __init__(self, voice, parent=None):
        super().__init__(parent)
        self.setObjectName("voice-picker-row")
        self.setProperty("voiceSelected", False)
        self._voice = voice
        self._selected = False
        self._hovered = False
        self.setFixedHeight(56)
        self._setup_ui()

    def _language_text(self) -> str:
        voice: Voice = self._voice
        return language_label(voice.language)

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        # Voice icon / avatar
        self._icon_label = QLabel()
        self._icon_label.setFixedSize(36, 36)
        self._icon_label.setText(self._voice.name[:1].upper())
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Icon color based on engine
        icon_colors = {
            "edge": "#0078d4",
            "piper": "#2ecc71",
            "kokoro": "#e74c3c",
            "silero": "#4c6cb9",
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
        name_label.setStyleSheet("font-size:14px; font-weight:600;")
        info_layout.addWidget(name_label)

        # Metadata row (language + engine badges)
        meta_layout = QHBoxLayout()
        meta_layout.setSpacing(6)

        # Language badge
        lang_badge = plain(QLabel(self._language_text()))
        lang_badge.setObjectName("lang-badge")
        lang_badge.setProperty("role", "voiceChip")
        meta_layout.addWidget(lang_badge)

        # Engine badge
        source_badge = plain(QLabel(self._voice.source.value.upper()))
        source_badge.setObjectName("engine-badge")
        source_colors = {
            "EDGE": "#0078d4",
            "PIPER": "#2ecc71",
            "KOKORO": "#e74c3c",
            "SILERO": "#4c6cb9",
            "AZURE": "#9b59b6",
            "ELEVENLABS": "#f39c12",
        }
        badge_color = source_colors.get(self._voice.source.value.upper(), "#808080")
        self._badge_color = badge_color
        source_badge.setProperty("role", "voiceChip")
        source_badge.setStyleSheet(f"border-left:3px solid {badge_color};")
        meta_layout.addWidget(source_badge)

        # Quality badge
        quality = {
            "low": "Низкое",
            "medium": "Среднее",
            "high": "Высокое",
            "premium": "Премиум",
            "neural": "Нейро",
        }
        quality_badge = plain(
            QLabel(quality.get(self._voice.quality.value, self._voice.quality.value))
        )
        quality_badge.setObjectName("quality-badge")
        quality_badge.setProperty("role", "voiceChip")
        meta_layout.addWidget(quality_badge)

        # Local/Cloud indicator
        symbol, availability = _availability(self._voice)
        indicator = QLabel(symbol)
        indicator.setAccessibleName(availability)
        indicator.setToolTip(availability)
        indicator.setObjectName("cloud-indicator")
        indicator.setProperty("role", "muted")
        meta_layout.addWidget(indicator)
        meta_layout.addStretch()
        info_layout.addLayout(meta_layout)

        layout.addLayout(info_layout)
        layout.addStretch()

        # Selection indicator
        select_icon = QLabel("◇")
        select_icon.setObjectName("select-icon")
        select_icon.setProperty("role", "muted")
        layout.addWidget(select_icon)
        self._select_icon = select_icon

    def _update_icon_style(self):
        """Update the icon avatar style."""
        color = self._icon_color
        if self._hovered and not self._selected:
            glow = "4px"
        else:
            glow = "2px"
        self._icon_label.setProperty("role", "voiceAvatar")
        self._icon_label.setStyleSheet(f"border: {glow} solid {color};")

    def set_selected(self, selected: bool):
        self._selected = selected
        self.setProperty("voiceSelected", selected)
        self._select_icon.setText("◆" if selected else "◇")
        for control in (self, self._select_icon):
            control.style().unpolish(control)
            control.style().polish(control)
            control.update()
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


def _cancel_silero_preview(state):
    job = state[0]
    if job is not None:
        engine, cancel = job
        cancel.set()
        if engine is not None:
            engine.cancel()


class VoicePicker(QWidget):
    """Main voice picker with search, filters, and card list."""

    selectionChanged = pyqtSignal(str)
    _sileroFinished = pyqtSignal(object)

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self._current_voice_id = None
        self._preview_busy = False
        self._page = 0
        self._setup_ui()
        # A cold Silero preview is owned independently of the widget. Cancel
        # only this worker and its playback when the picker is closed.
        from lindoma.ui.preview_controller import preview_controller

        self._output = preview_controller()
        self._lease = object()
        self._silero_preview = [None]
        self._sileroFinished.connect(self._silero_preview_done)
        state = self._silero_preview
        self.destroyed.connect(lambda _obj=None: _cancel_silero_preview(state))
        QApplication.instance().aboutToQuit.connect(self._cancel_silero_preview)
        if (
            isinstance(registry, VoiceRegistry)
            and os.environ.get("LINDOMA_EDGE_CATALOG_REFRESH", "1") != "0"
        ):
            # Use a normal Python daemon thread for I/O; no widget owns
            # a running QThread. Only this GUI timer updates widgets.
            self._edge_refresh_done = registry.start_edge_refresh()
            self._catalog_timer = QTimer(self)
            self._catalog_timer.timeout.connect(self._apply_edge_refresh)
            self._catalog_timer.start(150)

    @staticmethod
    def _fill_combo(combo: QComboBox, options: list[tuple[str, str]]) -> None:
        combo.clear()
        combo.addItem("Все")
        for label, value in options:
            combo.addItem(label, value)

    def _language_options(self) -> list[tuple[str, str]]:
        registry: VoiceRegistry = self._registry
        return language_options(registry.languages)

    def _source_options(self) -> list[tuple[str, str]]:
        registry: VoiceRegistry = self._registry
        return [(source.value, source.value) for source in registry.available_sources]

    def _apply_edge_refresh(self):
        if not self._edge_refresh_done.is_set():
            return
        self._catalog_timer.stop()
        if not self._registry.edge_catalog_refreshed:
            return
        for combo, options in (
            (self.lang_combo, self._language_options()),
            (self.source_combo, self._source_options()),
        ):
            previous = combo.currentText()
            blocked = combo.blockSignals(True)
            self._fill_combo(combo, options)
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
        self._search_edit.setAccessibleName("Поиск голосов")
        self._search_edit.setPlaceholderText("Поиск голосов...")
        self._search_edit.textChanged.connect(self._filter_voices)
        layout.addWidget(self._search_edit)

        # Filters row
        filter_layout = QGridLayout()
        filter_layout.setSpacing(8)
        filter_layout.setContentsMargins(0, 0, 0, 0)

        lang_label = QLabel("Язык:")
        lang_label.setProperty("role", "muted")
        self.lang_combo = QComboBox()
        self.lang_combo.setObjectName("filter-combo")
        self._fill_combo(self.lang_combo, self._language_options())
        self.lang_combo.currentTextChanged.connect(self._filter_voices)

        source_label = QLabel("Движок:")
        source_label.setProperty("role", "muted")
        self.source_combo = QComboBox()
        self.source_combo.setObjectName("filter-combo")
        self.source_combo.addItems(["Все"])
        for src in self._registry.available_sources:
            self.source_combo.addItem(src.value)
        self.source_combo.currentTextChanged.connect(self._filter_voices)

        sort_label = QLabel("Сортировка:")
        sort_label.setProperty("role", "muted")
        self.sort_combo = QComboBox()
        self.sort_combo.setObjectName("filter-combo")
        self.sort_combo.addItems(["Рекомендуемые", "Имя"])
        self.sort_combo.currentTextChanged.connect(self._filter_voices)

        for row, (label, combo) in enumerate(
            (
                (lang_label, self.lang_combo),
                (source_label, self.source_combo),
                (sort_label, self.sort_combo),
            )
        ):
            label.setBuddy(combo)
            combo.setAccessibleName(label.text().rstrip(":"))
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            combo.setMinimumContentsLength(6)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            filter_layout.addWidget(label, row, 0)
            filter_layout.addWidget(combo, row, 1)
        self._favorites_only = QCheckBox("Избранное")
        self._favorites_only.toggled.connect(self._filter_voices)
        filter_layout.addWidget(self._favorites_only, 3, 1)
        layout.addLayout(filter_layout)
        layout.addSpacing(4)

        pager = QHBoxLayout()
        self._page_caption = QLabel()
        self._page_caption.setProperty("role", "muted")
        pager.addWidget(self._page_caption, 1)
        self._previous, self._next = QPushButton("Назад"), QPushButton("Далее")
        for button, delta in ((self._previous, -1), (self._next, 1)):
            button.setProperty("role", "subtle")
            button.clicked.connect(lambda _checked=False, d=delta: self._turn_page(d))
            pager.addWidget(button)
        layout.addLayout(pager)

        # Voice list with card widgets
        self._list_widget = QListWidget(self)
        self._list_widget.setObjectName("voice-list")
        self._list_widget.setAccessibleName("Библиотека голосов")
        self._list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._list_widget.setEditTriggers(QListWidget.EditTrigger.NoEditTriggers)
        self._list_widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list_widget.currentItemChanged.connect(
            lambda item, _old: self._select_voice(item) if item else None
        )
        layout.addWidget(self._list_widget, 1)

        # Preview controls
        preview_layout = QGridLayout()
        preview_layout.setSpacing(8)
        preview_layout.setContentsMargins(0, 8, 0, 0)

        self.preview_btn = QPushButton("▶ Предпрослушать")
        self.preview_btn.setObjectName("accent-btn")
        self.preview_btn.setProperty("role", "accent")
        self.preview_btn.setEnabled(False)
        self.preview_btn.clicked.connect(self._play_preview)

        speed_label = QLabel("Скорость:")
        speed_label.setProperty("role", "muted")
        self.preview_speed = QDoubleSpinBox()
        self.preview_speed.setObjectName("speed-spin")
        self.preview_speed.setRange(0.5, 2.0)
        self.preview_speed.setValue(1.0)
        self.preview_speed.setSuffix("x")
        self.preview_speed.setDecimals(1)
        self.preview_speed.setSingleStep(0.1)
        self.preview_speed.setFixedWidth(80)

        preview_layout.addWidget(self.preview_btn, 0, 0)
        self._stop_preview = QPushButton("Стоп")
        self._stop_preview.setEnabled(False)
        self._stop_preview.clicked.connect(self._cancel_silero_preview)
        preview_layout.addWidget(self._stop_preview, 0, 1)
        speed_label.setBuddy(self.preview_speed)
        self.preview_speed.setAccessibleName("Скорость прослушивания")
        preview_layout.addWidget(speed_label, 1, 0)
        preview_layout.addWidget(self.preview_speed, 1, 1)
        self._favorite = QPushButton("В избранное")
        self._favorite.setProperty("role", "subtle")
        self._favorite.setEnabled(False)
        self._favorite.clicked.connect(self._toggle_favorite)
        preview_layout.addWidget(self._favorite, 2, 0, 1, 2)
        layout.addLayout(preview_layout)
        self._preview_status = plain(QLabel("Выберите голос для прослушивания."))
        self._preview_status.setProperty("role", "muted")
        self._preview_status.setWordWrap(True)
        layout.addWidget(self._preview_status)

        self._adaptive = (
            filter_layout,
            (
                lang_label,
                self.lang_combo,
                source_label,
                self.source_combo,
                sort_label,
                self.sort_combo,
                self._favorites_only,
            ),
            preview_layout,
            (self.preview_btn, self._stop_preview, speed_label, self.preview_speed, self._favorite),
        )
        self._wide_controls = False
        self._compact_min_width = super().minimumSizeHint().width()
        # Initial population so the list is not empty on start
        self._filter_voices()

    def minimumSizeHint(self):  # noqa: N802 - Qt naming
        # The wide row needs more room than the point where it collapses. If it
        # reported its own minimum, a parent could never shrink the picker back.
        hint = super().minimumSizeHint()
        if getattr(self, "_wide_controls", False):
            hint.setWidth(min(hint.width(), self._compact_min_width))
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "_adaptive"):
            return
        wide = self.width() >= 640
        if wide == self._wide_controls:
            return
        self._wide_controls = wide
        filters, widgets, previews, actions = self._adaptive
        for layout, items, compact in (
            (filters, widgets, [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1), (3, 1)]),
            (previews, actions, [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0)]),
        ):
            for widget in items:
                layout.removeWidget(widget)
            for i, widget in enumerate(items):
                row, col = (0, i) if wide else compact[i]
                layout.addWidget(widget, row, col)

    def _turn_page(self, delta):
        self._page += delta
        self._filter_voices(reset_page=False)

    def refresh_voices(self):
        self._filter_voices()

    def _toggle_favorite(self):
        voice_id = self._current_voice_id
        if not voice_id:
            return
        try:
            if self._registry.is_favorite(voice_id):
                self._registry.unfavorite_voice(voice_id)
            else:
                self._registry.favorite_voice(voice_id)
        except OSError:
            self._preview_status.setText(
                "Не удалось сохранить избранное. Проверьте права на запись и свободное место."
            )
            return
        self._filter_voices(reset_page=False)

    def _find_voices(self, filter_: VoiceFilter, search: str) -> list[Voice]:
        registry: VoiceRegistry = self._registry
        return [v for v in registry.filter_voices(filter_) if search in _search_text(v)]

    def _filter_voices(self, *_changed, reset_page=True):
        """Apply current filters and update card list."""
        from lindoma.voices.model import VoiceFilter

        source = self.source_combo.currentText()
        sort = self.sort_combo.currentText()
        search = self._search_edit.text().strip().casefold()

        filter_ = VoiceFilter(
            language=self.lang_combo.currentData(),
            source=source if source != "Все" else None,
            query=None,
            sort={
                "Рекомендуемые": "recommended",
                "Имя": "name",
            }.get(sort, "recommended"),
        )

        voices = self._find_voices(filter_, search)
        if self._favorites_only.isChecked():
            voices = [v for v in voices if self._registry.is_favorite(v.id)]
        page_size = 24
        count = len(voices)
        pages = (count + page_size - 1) // page_size
        self._page = 0 if reset_page else max(0, min(self._page, pages - 1))
        self._page_caption.setText(
            f"Найдено: {count}  ·  {self._page + 1} / {pages}" if pages else "Нет совпадений"
        )
        self._previous.setEnabled(self._page > 0)
        self._next.setEnabled(self._page + 1 < pages)
        voices = voices[self._page * page_size : (self._page + 1) * page_size]
        if not any(v.id == self._current_voice_id for v in voices):
            self._current_voice_id = None
        self._list_widget.blockSignals(True)
        self._list_widget.clear()

        for voice in voices:
            card = VoiceCard(voice)
            item = QListWidgetItem(self._list_widget)
            item.setData(Qt.ItemDataRole.UserRole, voice.id)
            item.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                _accessible_text(voice),
            )
            item.setSizeHint(QSize(0, 56))
            self._list_widget.setItemWidget(item, card)
            if voice.id == self._current_voice_id:
                self._list_widget.setCurrentItem(item)
                card.set_selected(True)

        # Update empty state
        if not voices:
            empty_label = QLabel("Голоса не найдены")
            empty_label.setProperty("role", "muted")
            empty_label.setContentsMargins(8, 4, 8, 4)
            empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            item = QListWidgetItem(self._list_widget)
            item.setSizeHint(QSize(0, 40))
            self._list_widget.setItemWidget(item, empty_label)

        self._list_widget.blockSignals(False)
        self._update_actions()

    def _update_actions(self):
        voice_id = self._current_voice_id
        voice = self._registry.get_voice_by_id(voice_id) if voice_id else None
        usable = voice is not None and (
            voice.source.value not in ("piper", "silero", "kokoro") or voice.is_local
        )
        self.preview_btn.setEnabled(bool(usable) and not self._preview_busy)
        self._favorite.setEnabled(bool(voice_id))
        self._favorite.setText(
            "Убрать из избранного"
            if voice_id and self._registry.is_favorite(voice_id)
            else "В избранное"
        )
        if not self._preview_busy:
            self._preview_status.setText(
                "Выберите голос для прослушивания."
                if not voice_id
                else ("Голос готов к выбору." if usable else "Сначала установите голос в каталоге.")
            )
        return usable

    def _select_voice(self, item):
        """Handle voice selection."""
        voice_id = item.data(Qt.ItemDataRole.UserRole)
        if voice_id is None:
            return
        self._current_voice_id = voice_id

        # Update selection visual
        for i in range(self._list_widget.count()):
            widget = self._list_widget.itemWidget(self._list_widget.item(i))
            if widget and hasattr(widget, "set_selected"):
                widget.set_selected(False)

        card = self._list_widget.itemWidget(item)
        if card is not None:
            card.set_selected(True)

        if self._update_actions():
            self.selectionChanged.emit(self._current_voice_id)

    def _play_preview(self):
        """Synthesize and play a preview in a cancellable background job."""
        if not self._current_voice_id:
            return

        voice = self._registry.get_voice_by_id(self._current_voice_id)
        if not voice:
            return
        if voice.source.value in ("piper", "silero", "kokoro") and not voice.is_local:
            self._preview_status.setText("Сначала установите голос в каталоге.")
            return

        engine = self._registry.engines.get(voice.source.value)
        if engine is None:
            engine = self._registry.engines.get(voice.source)
        if engine is None:
            self._preview_status.setText("Движок недоступен. Проверьте установку.")
            return

        from lindoma.ui.voice_catalog import preview_text

        sample = preview_text(str(getattr(voice, "language", "")))
        speed = self.preview_speed.value()
        voice_id = self._current_voice_id

        if self._preview_busy:
            return
        if voice.source.value == "silero" and not engine.is_ready():
            self._preview_status.setText("Сначала установите Silero RU в каталоге голосов.")
            return
        owner, output = self._lease, self._output
        state = self._silero_preview
        cancel = output.begin(owner, lambda: _cancel_silero_preview(state))
        if cancel is None:
            self._preview_status.setText(
                "Во время сессии предпрослушивание недоступно."
                if output.streaming
                else "Другое превью уже выполняется."
            )
            return
        silero = voice.source.value == "silero"
        self._silero_preview[0] = engine if silero else None, cancel
        self._preview_busy = True
        self.preview_btn.setEnabled(False)
        self._stop_preview.setEnabled(True)
        self._preview_status.setText("Подготовка прослушивания…")
        finished = self._sileroFinished

        def run():
            error = None
            try:
                opts = {"cancel_event": cancel} if silero else {}
                if not cancel.is_set():
                    audio = engine.speak(sample, voice_id, speed=speed, **opts)
                    if not cancel.is_set():
                        output.play(audio, cancel)
            except Exception as exc:
                error = str(exc)
            finally:
                try:
                    if silero:
                        engine.close()
                except Exception:
                    error = "Не удалось закрыть движок."
                try:
                    output.released.emit(owner)
                    finished.emit("остановлено" if cancel.is_set() else error)
                except RuntimeError:
                    pass  # picker was destroyed

        self._preview_worker = Thread(target=run, daemon=True, name="lindoma-picker-preview")
        self._preview_worker.start()

    def _cancel_silero_preview(self):
        _cancel_silero_preview(self._silero_preview)
        if self._preview_busy:
            self._stop_preview.setEnabled(False)
            self._preview_status.setText("Остановка прослушивания…")

    def closeEvent(self, event):
        self._cancel_silero_preview()
        super().closeEvent(event)

    def _silero_preview_done(self, error):
        self._silero_preview[0] = None
        self._preview_busy = False
        self._stop_preview.setEnabled(False)
        self._update_actions()
        self._preview_status.setText(
            f"Прослушивание: {error}" if error else "Прослушивание завершено."
        )
