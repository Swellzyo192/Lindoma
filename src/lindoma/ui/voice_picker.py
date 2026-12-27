"""VoicePicker — searchable, filterable voice library GUI with cards."""

from __future__ import annotations

from threading import Event, Thread
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, QSignalBlocker, QSize, Qt, QTimer, pyqtSignal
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

from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.language_filter import LanguageFilter, accepts
from lindoma.ui.languages import language_label
from lindoma.ui.safe_text import plain
from lindoma.ui.speed_control import speed_row
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from lindoma.tts.silero_engine import SileroEngine
    from lindoma.voices.model import Voice, VoiceFilter
    from lindoma.voices.registry import VoiceRegistry

# ============================================
# Voice Card Widget
# ============================================


def _is_local_engine(voice: Voice) -> bool:
    spec = ENGINES.get(voice.source.value)
    return spec is not None and not spec.cloud


def _availability(voice: Voice) -> tuple[str, str]:
    if _is_local_engine(voice):
        return (
            ("✓", tr("Установлен", "Installed"))
            if voice.is_local
            else ("↓", tr("Требуется установка", "Not installed"))
        )
    return "☁", tr("Облачный голос", "Cloud voice")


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
            "low": tr("Низкое", "Low"),
            "medium": tr("Среднее", "Medium"),
            "high": tr("Высокое", "High"),
            "premium": tr("Премиум", "Premium"),
            "neural": tr("Нейро", "Neural"),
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


class _PreviewJob(QObject):
    """The running preview; its thread keeps it alive when the picker is gone."""

    finished = pyqtSignal(object)  # error text or None

    def __init__(self) -> None:
        super().__init__()
        self.engine: SileroEngine | None = None
        self.stop = Event()

    def cancel(self) -> None:
        self.stop.set()
        if self.engine is not None:
            self.engine.cancel()


class VoicePicker(QWidget):
    """Main voice picker with search, filters, and card list."""

    selectionChanged = pyqtSignal(str)
    # The user asked to read the chat with this voice.
    voice_chosen = pyqtSignal(str)
    edge_voices_updated = pyqtSignal()

    def __init__(self, registry: VoiceRegistry) -> None:
        super().__init__()
        self._registry = registry
        self._current_voice_id: str | None = None
        self._preview_busy = False
        self._page = 0
        self._setup_ui()
        # A cold Silero preview is owned independently of the widget. Cancel
        # only this worker and its playback when the picker is closed.
        from lindoma.ui.preview_controller import preview_controller

        self._output = preview_controller()
        self._lease = object()
        self._job = _PreviewJob()
        self._job.finished.connect(self._silero_preview_done)
        # Not a lambda: the garbage collector may clear it before the signal arrives, and
        # an exception in a slot aborts the process.
        self.destroyed.connect(self._job.cancel)
        QApplication.instance().aboutToQuit.connect(self._cancel_silero_preview)
        self._catalog_timer = QTimer(self)
        self._catalog_timer.setInterval(150)
        self._catalog_timer.timeout.connect(self._apply_edge_refresh)

    @staticmethod
    def _fill_combo(combo: QComboBox, options: list[tuple[str, str]]) -> None:
        combo.clear()
        combo.addItem(tr("Все", "All"))
        for label, value in options:
            combo.addItem(label, value)

    def _fill_languages(self) -> None:
        self.lang_combo.set_options(
            (voice.id, voice.language) for voice in self._registry.get_all_voices()
        )

    def _source_options(self) -> list[tuple[str, str]]:
        return [(source.value, source.value) for source in self._registry.available_sources]

    def _pager_row(self) -> QHBoxLayout:
        pager = QHBoxLayout()
        self._page_caption = QLabel()
        self._page_caption.setProperty("role", "muted")
        pager.addWidget(self._page_caption, 1)
        self._previous, self._next = (
            QPushButton(tr("Назад", "Back")),
            QPushButton(tr("Далее", "Next")),
        )
        for button, delta in ((self._previous, -1), (self._next, 1)):
            button.setProperty("role", "subtle")
            button.clicked.connect(lambda _checked=False, d=delta: self._turn_page(d))
            pager.addWidget(button)
        return pager

    def _make_edge_button(self) -> QPushButton:
        button = QPushButton(tr("Обновить голоса Edge", "Update the Edge voices"))
        button.clicked.connect(self._start_edge_refresh)
        button.hide()
        return button

    def _on_source_changed(self, source: str) -> None:
        self._edge_button.setVisible(source == "edge")
        self._filter_voices()

    def _start_edge_refresh(self) -> None:
        self._edge_button.setEnabled(False)
        self._preview_status.setText(tr("Обновляю голоса Edge…", "Updating the Edge voices…"))
        # The registry owns the thread: closing the picker does not have to wait for it.
        self._edge_refresh_done = self._registry.start_edge_refresh()
        self._catalog_timer.start()

    def _apply_edge_refresh(self) -> None:
        if not self._edge_refresh_done.is_set():
            return
        self._catalog_timer.stop()
        self._edge_button.setEnabled(True)
        if not self._registry.edge_catalog_refreshed:
            self._preview_status.setText(
                tr(
                    "Не удалось обновить голоса Edge. Проверьте интернет.",
                    "The Edge voices were not updated. Check the internet connection.",
                )
            )
            return
        self._preview_status.setText(tr("Голоса Edge обновлены.", "The Edge voices are updated."))
        self._fill_languages()
        with QSignalBlocker(self.source_combo):
            previous = self.source_combo.currentText()
            self._fill_combo(self.source_combo, self._source_options())
            self.source_combo.setCurrentText(previous)
        self._filter_voices()
        self.edge_voices_updated.emit()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Search bar — kept as an explicit reference so _filter_voices()
        # never has to walk the child tree with findChild().
        self._search_edit = QLineEdit(self)
        self._search_edit.setObjectName("search-input")
        self._search_edit.setAccessibleName(tr("Поиск голосов", "Find voices"))
        self._search_edit.setPlaceholderText(tr("Поиск голосов...", "Find voices..."))
        self._search_edit.textChanged.connect(self._filter_voices)
        layout.addWidget(self._search_edit)

        # Filters row
        filter_layout = QGridLayout()
        filter_layout.setSpacing(8)
        filter_layout.setContentsMargins(0, 0, 0, 0)

        lang_label = QLabel(tr("Язык:", "Language:"))
        lang_label.setProperty("role", "muted")
        self.lang_combo = LanguageFilter()
        self._fill_languages()
        self.lang_combo.changed.connect(self.refresh_voices)

        source_label = QLabel(tr("Движок:", "Engine:"))
        source_label.setProperty("role", "muted")
        self.source_combo = QComboBox()
        self.source_combo.setObjectName("filter-combo")
        self._fill_combo(self.source_combo, self._source_options())
        self.source_combo.currentTextChanged.connect(self._on_source_changed)

        sort_label = QLabel(tr("Сортировка:", "Sort by:"))
        sort_label.setProperty("role", "muted")
        self.sort_combo = self._make_sort_combo()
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
        self._favorites_only = QCheckBox(tr("Избранное", "Favorites"))
        self._favorites_only.toggled.connect(self._filter_voices)
        filter_layout.addWidget(self._favorites_only, 3, 1)
        layout.addLayout(filter_layout)
        self._edge_button = self._make_edge_button()
        layout.addWidget(self._edge_button)
        layout.addSpacing(4)

        layout.addLayout(self._pager_row())

        # Voice list with card widgets
        self._list_widget = QListWidget(self)
        self._list_widget.setObjectName("voice-list")
        self._list_widget.setAccessibleName(tr("Библиотека голосов", "Voice library"))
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

        self.preview_btn = QPushButton(tr("▶ Предпрослушать", "▶ Preview"))
        self.preview_btn.setObjectName("accent-btn")
        self.preview_btn.setProperty("role", "accent")
        self.preview_btn.setEnabled(False)
        self.preview_btn.clicked.connect(self._play_preview)

        speed_label = QLabel(tr("Скорость:", "Rate:"))
        speed_label.setProperty("role", "muted")
        self.preview_speed = QDoubleSpinBox()
        self.preview_speed.setObjectName("speed-spin")
        self.preview_speed.setRange(0.5, 2.0)
        self.preview_speed.setValue(1.0)
        self.preview_speed.setSuffix("x")
        self.preview_speed.setDecimals(1)
        self.preview_speed.setSingleStep(0.1)
        self.preview_speed.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        speed_buttons = speed_row(
            self.preview_speed, self.preview_speed.stepDown, self.preview_speed.stepUp
        )

        preview_layout.addWidget(self.preview_btn, 0, 0)
        self._stop_preview = QPushButton(tr("Стоп", "Stop"))
        self._stop_preview.setEnabled(False)
        self._stop_preview.clicked.connect(self._cancel_silero_preview)
        preview_layout.addWidget(self._stop_preview, 0, 1)
        speed_label.setBuddy(self.preview_speed)
        self.preview_speed.setAccessibleName(tr("Скорость прослушивания", "Preview rate"))
        preview_layout.addWidget(speed_label, 1, 0)
        preview_layout.addWidget(speed_buttons, 1, 1)
        self._favorite = QPushButton(tr("В избранное", "Add to favorites"))
        self._favorite.setProperty("role", "subtle")
        self._favorite.setEnabled(False)
        self._favorite.clicked.connect(self._toggle_favorite)
        preview_layout.addWidget(self._favorite, 2, 1)
        self.use_button = self._make_use_button()
        preview_layout.addWidget(self.use_button, 2, 0)
        layout.addLayout(preview_layout)
        self._preview_status = plain(
            QLabel(tr("Выберите голос для прослушивания.", "Select a voice to preview."))
        )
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
            (
                self.preview_btn,
                self._stop_preview,
                speed_label,
                speed_buttons,
                self.use_button,
                self._favorite,
            ),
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
            (previews, actions, [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1)]),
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
        self._fill_languages()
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
                tr(
                    "Не удалось сохранить избранное. Проверьте права на запись и свободное место.",
                    "Could not save the favorites. Check the permissions and the free space.",
                )
            )
            return
        self._filter_voices(reset_page=False)

    def _find_voices(self, filter_: VoiceFilter, search: str) -> list[Voice]:
        languages = self.lang_combo.selected
        return [
            voice
            for voice in self._registry.filter_voices(filter_)
            if accepts(languages, voice.language, voice.id) and search in _search_text(voice)
        ]

    def _filter_voices(self, *_changed: object, reset_page: bool = True) -> None:
        """Apply current filters and update card list."""
        from lindoma.voices.model import VoiceFilter

        search = self._search_edit.text().strip().casefold()

        filter_ = VoiceFilter(
            source=self.source_combo.currentData(),
            query=None,
            sort=self.sort_combo.currentData(),
        )

        voices = self._find_voices(filter_, search)
        if self._favorites_only.isChecked():
            voices = [v for v in voices if self._registry.is_favorite(v.id)]
        page_size = 24
        count = len(voices)
        pages = (count + page_size - 1) // page_size
        self._page = 0 if reset_page else max(0, min(self._page, pages - 1))
        self._page_caption.setText(
            tr("Найдено: {0}  ·  {1} / {2}", "Found: {0}  ·  {1} / {2}").format(
                count, self._page + 1, pages
            )
            if pages
            else tr("Нет совпадений", "No matches")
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

        if not voices:
            self._show_no_voices()

        self._list_widget.blockSignals(False)
        self._update_actions()

    def _show_no_voices(self) -> None:
        empty_label = QLabel(tr("Голоса не найдены", "No voices found"))
        empty_label.setProperty("role", "muted")
        empty_label.setContentsMargins(8, 4, 8, 4)
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        item = QListWidgetItem(self._list_widget)
        item.setSizeHint(QSize(0, 40))
        self._list_widget.setItemWidget(item, empty_label)

    def _update_actions(self):
        voice_id = self._current_voice_id
        voice = self._registry.get_voice_by_id(voice_id) if voice_id else None
        usable = voice is not None and (not _is_local_engine(voice) or voice.is_local)
        self.preview_btn.setEnabled(bool(usable) and not self._preview_busy)
        self.use_button.setEnabled(usable)
        self._favorite.setEnabled(bool(voice_id))
        self._favorite.setText(
            tr("Убрать из избранного", "Remove from favorites")
            if voice_id and self._registry.is_favorite(voice_id)
            else tr("В избранное", "Add to favorites")
        )
        if not self._preview_busy:
            self._preview_status.setText(
                tr("Выберите голос для прослушивания.", "Select a voice to preview.")
                if not voice_id
                else tr("Голос готов к выбору.", "The voice is ready.")
                if usable
                else tr(
                    "Сначала установите голос в каталоге.",
                    "Install the voice in the catalog first.",
                )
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

    @staticmethod
    def _make_sort_combo() -> QComboBox:
        combo = QComboBox()
        combo.addItem(tr("Рекомендуемые", "Recommended"), "recommended")
        combo.addItem(tr("Имя", "Name"), "name")
        return combo

    def _make_use_button(self) -> QPushButton:
        button = QPushButton(tr("Выбрать для озвучки", "Use for the stream"))
        button.setEnabled(False)
        button.clicked.connect(self._choose_voice)
        return button

    def _choose_voice(self) -> None:
        if self._current_voice_id:
            self.voice_chosen.emit(self._current_voice_id)

    def _play_preview(self):
        """Synthesize and play a preview in a cancellable background job."""
        if not self._current_voice_id:
            return

        voice = self._registry.get_voice_by_id(self._current_voice_id)
        if not voice:
            return
        if _is_local_engine(voice) and not voice.is_local:
            self._preview_status.setText(
                tr(
                    "Сначала установите голос в каталоге.",
                    "Install the voice in the catalog first.",
                )
            )
            return

        engine = self._registry.engines.get(voice.source.value)
        if engine is None:
            engine = self._registry.engines.get(voice.source)
        if engine is None:
            self._preview_status.setText(
                tr(
                    "Движок недоступен. Проверьте установку.",
                    "The engine is unavailable. Check the installation.",
                )
            )
            return

        from lindoma.ui.voice_catalog import preview_text

        sample = preview_text(str(getattr(voice, "language", "")))
        speed = self.preview_speed.value()
        voice_id = self._current_voice_id

        if self._preview_busy:
            return
        own_process = voice.source in ENGINES and ENGINES[voice.source].own_process
        if own_process and not engine.is_ready():
            self._preview_status.setText(
                tr(
                    "Сначала установите Silero в каталоге голосов.",
                    "Install Silero in the voice catalog first.",
                )
            )
            return
        owner, output = self._lease, self._output
        job = self._job
        cancel = output.begin(owner, job.cancel)
        if cancel is None:
            self._preview_status.setText(
                tr(
                    "Во время сессии предпрослушивание недоступно.",
                    "Previews are unavailable during a session.",
                )
                if output.streaming
                else tr("Другое превью уже выполняется.", "Another preview is playing.")
            )
            return
        job.engine, job.stop = engine if own_process else None, cancel
        self._preview_busy = True
        self.preview_btn.setEnabled(False)
        self._stop_preview.setEnabled(True)
        self._preview_status.setText(tr("Подготовка прослушивания…", "Preparing the preview…"))

        def run():
            error = None
            try:
                opts = {"cancel_event": cancel} if own_process else {}
                if not cancel.is_set():
                    audio = engine.speak(sample, voice_id, speed=speed, **opts)
                    if not cancel.is_set():
                        output.play(audio, cancel)
            except Exception as exc:
                error = error_text(exc)
            finally:
                try:
                    if own_process:
                        engine.close()
                except Exception:
                    error = tr("Не удалось закрыть движок.", "Could not close the engine.")
                try:
                    output.released.emit(owner)
                    job.finished.emit(tr("остановлено", "stopped") if cancel.is_set() else error)
                except RuntimeError:
                    pass  # the application is gone together with the output

        self._preview_worker = Thread(target=run, daemon=True, name="lindoma-picker-preview")
        self._preview_worker.start()

    def _cancel_silero_preview(self):
        self._job.cancel()
        if self._preview_busy:
            self._stop_preview.setEnabled(False)
            self._preview_status.setText(tr("Остановка прослушивания…", "Stopping the preview…"))

    def closeEvent(self, event):
        self._cancel_silero_preview()
        super().closeEvent(event)

    def _silero_preview_done(self, error: str | None) -> None:
        self._job.engine = None
        self._preview_busy = False
        self._stop_preview.setEnabled(False)
        self._update_actions()
        self._preview_status.setText(
            tr("Прослушивание: {0}", "Preview: {0}").format(error)
            if error
            else tr("Прослушивание завершено.", "The preview is over.")
        )
