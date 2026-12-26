"""VoicePicker — searchable, filterable voice library GUI with cards."""

from __future__ import annotations

from threading import Thread
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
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

from lindoma.core.privacy import edge_refresh_enabled
from lindoma.hardware.performance import PerformanceUnavailable
from lindoma.ui.i18n import tr
from lindoma.ui.language_filter import LanguageFilter, accepts, universal
from lindoma.ui.languages import language_label
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.speed_control import SpeedControl
from lindoma.voices.registry import VoiceRegistry

if TYPE_CHECKING:
    from lindoma.voices.model import Voice, VoiceFilter
    from lindoma.voices.registry import VoiceRegistry

# ============================================
# Voice Card Widget
# ============================================


def _availability(voice):
    if voice.source.value in ("piper", "kokoro", "silero"):
        return (
            ("✓", tr("Установлен", "Installed"))
            if voice.is_local
            else ("↓", tr("Требуется установка", "Installation required"))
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
        name_label.setToolTip(tooltip(self._voice.name))
        name_label.setMinimumWidth(0)
        name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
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

        layout.addLayout(info_layout, 1)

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
    can_apply = pyqtSignal(bool)
    _sileroFinished = pyqtSignal(object)
    _voiceSnapshot = pyqtSignal(object)

    def __init__(self, registry: VoiceRegistry) -> None:
        super().__init__()
        self._snapshot = [] if type(registry) is VoiceRegistry else None
        self._scan_busy = self._scan_dirty = False
        self._voiceSnapshot.connect(self._finish_scan, Qt.ConnectionType.QueuedConnection)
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
        self._silero_preview = [None]
        self._sileroFinished.connect(self._silero_preview_done)
        state = self._silero_preview
        self.destroyed.connect(lambda _obj=None: _cancel_silero_preview(state))
        QApplication.instance().aboutToQuit.connect(self._cancel_silero_preview)
        if type(registry) is VoiceRegistry:
            self.refresh_voices()
        if isinstance(registry, VoiceRegistry) and edge_refresh_enabled():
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

    def _source_options(self) -> list[tuple[str, str]]:
        return [(source.value, source.value) for source in self._registry.available_sources]

    def _apply_edge_refresh(self):
        if not self._edge_refresh_done.is_set():
            return
        self._catalog_timer.stop()
        if not self._registry.edge_catalog_refreshed:
            return
        self.refresh_voices()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Search bar — kept as an explicit reference so _filter_voices()
        # never has to walk the child tree with findChild().
        self._search_edit = QLineEdit(self)
        self._search_edit.setObjectName("search-input")
        self._search_edit.setAccessibleName(tr("Поиск голосов", "Search voices"))
        self._search_edit.setPlaceholderText(tr("Поиск голосов...", "Search voices…"))
        self._search_edit.textChanged.connect(self._filter_voices)
        layout.addWidget(self._search_edit)

        # Filters row
        filter_layout = QGridLayout()
        filter_layout.setSpacing(8)
        filter_layout.setContentsMargins(0, 0, 0, 0)

        lang_label = QLabel(tr("Язык:", "Language:"))
        lang_label.setProperty("role", "muted")
        self.lang_combo = LanguageFilter(tr("Все", "All"))
        self.lang_combo.setObjectName("filter-combo")
        self.lang_combo.set_options(
            [] if type(self._registry) is VoiceRegistry else self._registry.languages
        )
        self.lang_combo.changed.connect(self._filter_voices)

        source_label = QLabel(tr("Движок:", "Engine:"))
        source_label.setProperty("role", "muted")
        self.source_combo = QComboBox()
        self.source_combo.setObjectName("filter-combo")
        self.source_combo.addItems([tr("Все", "All")])
        # Friend contract: real registries expose their sources up front so a
        # filter can be preselected before the first background refresh.
        for src in getattr(self._registry, "available_sources", ()):
            self.source_combo.addItem(src.value)
        self.source_combo.currentTextChanged.connect(self._filter_voices)

        sort_label = QLabel(tr("Сортировка:", "Sort:"))
        sort_label.setProperty("role", "muted")
        self.sort_combo = QComboBox()
        self.sort_combo.setObjectName("filter-combo")
        self.sort_combo.addItems([tr("Рекомендуемые", "Recommended"), tr("Имя", "Name")])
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
        layout.addSpacing(4)

        pager = QHBoxLayout()
        self._page_caption = QLabel()
        self._page_caption.setProperty("role", "muted")
        pager.addWidget(self._page_caption, 1)
        self._previous, self._next = (
            QPushButton(tr("Назад", "Previous")),
            QPushButton(tr("Далее", "Next")),
        )
        for button, delta in ((self._previous, -1), (self._next, 1)):
            button.setProperty("role", "subtle")
            button.clicked.connect(lambda _checked=False, d=delta: self._turn_page(d))
            pager.addWidget(button)
        layout.addLayout(pager)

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

        speed_label = QLabel(tr("Скорость (1× — обычная)", "Speed (1× is normal)"))
        speed_label.setProperty("role", "muted")
        speed_label.setWordWrap(True)
        self._preview_speed_control = SpeedControl(
            accessible_name=tr("Скорость прослушивания", "Preview speed")
        )
        self.preview_speed = self._preview_speed_control.editor
        self.preview_speed.setObjectName("speed-spin")

        preview_layout.addWidget(self.preview_btn, 0, 0)
        self._stop_preview = QPushButton(tr("Стоп", "Stop"))
        self._stop_preview.setEnabled(False)
        self._stop_preview.clicked.connect(self._cancel_silero_preview)
        preview_layout.addWidget(self._stop_preview, 0, 1)
        speed_label.setBuddy(self.preview_speed)
        self.preview_speed.setAccessibleName(tr("Скорость прослушивания", "Preview speed"))
        preview_layout.addWidget(speed_label, 1, 0)
        preview_layout.addWidget(self._preview_speed_control, 1, 1)
        self._favorite = QPushButton(tr("В избранное", "Add to favorites"))
        self._favorite.setProperty("role", "subtle")
        self._favorite.setEnabled(False)
        self._favorite.clicked.connect(self._toggle_favorite)
        preview_layout.addWidget(self._favorite, 2, 0, 1, 2)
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
                self._preview_speed_control,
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
        if self._scan_busy:
            self._scan_dirty = True
            return
        if getattr(self, "_snapshot", None) == []:
            # Integration contract: the FIRST fill is synchronous so the caption
            # and cards are correct immediately (no "Checking voices…" window).
            self._scan_busy = True
            result = None
            try:
                from lindoma.voices.model import VoiceFilter

                result = self._registry.filter_voices(VoiceFilter(sort="popularity"))
            except Exception:
                result = None
            self._finish_scan(result)
            return
        self._scan_busy = True
        if getattr(self, "_snapshot", None) == [] and hasattr(self, "_page_caption"):
            self._page_caption.setText(tr("Проверяем голоса…", "Checking voices…"))

        def scan():
            try:
                from lindoma.voices.model import VoiceFilter

                result = self._registry.filter_voices(VoiceFilter(sort="popularity"))
            except Exception:
                result = None
            try:
                self._voiceSnapshot.emit(result)
            except RuntimeError:
                pass

        Thread(target=scan, name="lindoma-picker-voices", daemon=True).start()

    def _finish_scan(self, result):
        self._scan_busy = False
        if self._scan_dirty:
            self._scan_dirty = False
            self.refresh_voices()
            return
        if result is not None:
            self._snapshot = list(result)
            # A slot exception escapes into C++ and hard-crashes the process
            # (Qt 6.12 does not swallow Python exceptions from signals).
            # set_options AttributeError is expected on plain QComboBox (tests);
            # the remaining UI-refresh body is guarded against any other escape.
            try:
                self.lang_combo.set_options(
                    (v.language for v in result), any(universal(v.id, v.source) for v in result)
                )
            except AttributeError:
                pass  # plain QComboBox without the popup filter (tests / minimal widgets)
            try:
                for combo, values in (
                    (
                        self.source_combo,
                        sorted({str(getattr(v.source, "value", v.source)) for v in result}),
                    ),
                ):
                    old = combo.currentText()
                    blocked = combo.blockSignals(True)
                    combo.clear()
                    combo.addItems([tr("Все", "All"), *values])
                    if combo.findText(old) >= 0:
                        combo.setCurrentText(old)
                    combo.blockSignals(blocked)
                self._filter_voices(reset_page=False)
            except Exception:
                pass

    def _lookup(self, voice_id):
        if self._snapshot is None:
            return self._registry.get_voice_by_id(voice_id)
        return next((v for v in self._snapshot if v.id == voice_id), None)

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
                    "Could not save favorites. Check folder permissions and free space.",
                )
            )
            return
        self._filter_voices(reset_page=False)

    def _find_voices(self, filter_: VoiceFilter, search: str) -> list[Voice]:
        return [v for v in self._registry.filter_voices(filter_) if search in _search_text(v)]

    def _filter_voices(self, *_changed, reset_page=True):
        """Apply current filters and update card list."""
        from lindoma.voices.model import VoiceFilter

        lang = self.lang_combo.selected
        source = self.source_combo.currentText()
        sort = self.sort_combo.currentText()
        search = self._search_edit.text().strip().casefold()

        filter_ = VoiceFilter(
            language=None,
            source=source if source != tr("Все", "All") else None,
            query=None,
            sort={
                tr("Рекомендуемые", "Recommended"): "recommended",
                tr("Имя", "Name"): "name",
            }.get(sort, "recommended"),
        )

        if self._snapshot is None:
            voices = self._registry.filter_voices(filter_)
            if (
                type(self._registry) is VoiceRegistry
                and not filter_.language
                and not filter_.source
                and filter_.sort == "popularity"
            ):
                self._snapshot = list(voices)
        else:
            voices = [
                v
                for v in self._snapshot
                if (not filter_.language or v.language == filter_.language.lower())
                and (not filter_.source or v.source == filter_.source)
            ]
            if filter_.sort == "name":
                voices.sort(key=lambda v: v.name.lower())
        if lang:
            voices = [v for v in voices if accepts(lang, v.language, v.id, v.source)]
        if search:
            voices = [v for v in voices if search in _search_text(v)]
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
            item.setData(Qt.ItemDataRole.AccessibleTextRole, _accessible_text(voice))
            item.setSizeHint(QSize(0, max(56, card.sizeHint().height())))
            self._list_widget.setItemWidget(item, card)
            if voice.id == self._current_voice_id:
                self._list_widget.setCurrentItem(item)
                card.set_selected(True)

        # Update empty state
        if not voices:
            empty_label = QLabel(tr("Голоса не найдены", "No voices found"))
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
        voice = self._lookup(voice_id) if voice_id else None
        usable = voice is not None and (
            voice.source.value not in ("piper", "silero", "kokoro") or voice.is_local
        )
        self.can_apply.emit(bool(usable) and not self._preview_busy)
        self.preview_btn.setEnabled(bool(usable) and not self._preview_busy)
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
                else (
                    tr("Голос готов к выбору.", "Voice ready to select.")
                    if usable
                    else tr(
                        "Сначала установите голос в каталоге.",
                        "Install the voice from the catalog first.",
                    )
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

    def _play_preview(self):
        """Synthesize and play a preview in a cancellable background job."""
        if not self._current_voice_id:
            return

        voice = self._lookup(self._current_voice_id)
        if not voice:
            return
        if voice.source.value in ("piper", "silero", "kokoro") and not voice.is_local:
            self._preview_status.setText(
                tr(
                    "Сначала установите голос в каталоге.",
                    "Install the voice from the catalog first.",
                )
            )
            return

        registry = self._registry
        source = voice.source
        if source.value == "edge":
            from lindoma.core.privacy import offline_enabled

            if offline_enabled():
                self._preview_status.setText(
                    tr(
                        "Edge требует интернет. В автономном режиме выберите локальный голос.",
                        "Edge needs internet. Choose a local voice in offline mode.",
                    )
                )
                return
        from lindoma.ui.voice_catalog import preview_text

        sample = preview_text(str(getattr(voice, "language", "")))
        speed = self.preview_speed.value()
        voice_id = self._current_voice_id

        if self._preview_busy:
            return
        owner, output = self._lease, self._output
        state = self._silero_preview
        cancel = output.begin(owner, lambda: _cancel_silero_preview(state))
        if cancel is None:
            self._preview_status.setText(
                tr(
                    "Во время сессии предпрослушивание недоступно.",
                    "Preview is unavailable during a session.",
                )
                if output.streaming
                else tr("Другое превью уже выполняется.", "Another preview is playing.")
            )
            return
        silero = voice.source.value == "silero"
        self._silero_preview[0] = None, cancel
        self._preview_busy = True
        self.preview_btn.setEnabled(False)
        self._stop_preview.setEnabled(True)
        self._preview_status.setText(tr("Подготовка прослушивания…", "Preparing preview…"))
        finished = self._sileroFinished

        def run():
            engine = None
            error = None
            try:
                # The public engines property constructs EVERY optional backend;
                # a missing unrelated provider must not break the chosen voice.
                if type(registry) is VoiceRegistry:
                    engine = registry._get_engine(source.value)
                else:
                    engines = registry.engines
                    engine = engines.get(source.value) or engines.get(source)
                if engine is None:
                    error = tr(
                        "Движок недоступен. Проверьте установку.",
                        "Engine unavailable. Check the installation.",
                    )
                    return
                if silero:
                    state[0] = engine, cancel
                    if not engine.is_ready(voice_id):
                        error = tr(
                            "Установите или восстановите выбранный пакет Silero в каталоге.",
                            "Install or repair the selected Silero pack in the catalog.",
                        )
                        return
                opts = {"cancel_event": cancel} if silero else {}
                if not cancel.is_set():
                    audio = engine.speak(sample, voice_id, speed=speed, **opts)
                    if not cancel.is_set():
                        output.play(audio, cancel)
            except PerformanceUnavailable:
                error = tr(
                    "Выбранное вычислительное устройство недоступно. Проверьте Настройки → Производительность.",
                    "The selected compute device is unavailable. Check Settings → Performance.",
                )
            except Exception as exc:
                from lindoma.tts.silero_engine import SileroWorkerError
                from lindoma.ui.silero_status import log_silero_failure, silero_failure_message

                if isinstance(exc, SileroWorkerError):
                    log_silero_failure(exc, "preview")
                error = (
                    silero_failure_message(exc)
                    if isinstance(exc, SileroWorkerError)
                    else tr(
                        "Не удалось воспроизвести пример. Проверьте голос и аудиовыход.",
                        "Could not play the preview. Check the voice and audio output.",
                    )
                )
            finally:
                try:
                    from lindoma.core.stream_buffer import StreamOptions

                    if (
                        silero
                        and engine is not None
                        and (type(registry) is not VoiceRegistry or not StreamOptions.load().retain)
                    ):
                        engine.close()
                except Exception:
                    error = tr("Не удалось закрыть движок.", "Could not close the engine.")
                try:
                    output.released.emit(owner)
                    finished.emit(tr("остановлено", "stopped") if cancel.is_set() else error)
                except RuntimeError:
                    pass  # picker was destroyed

        self._preview_worker = Thread(target=run, daemon=True, name="lindoma-picker-preview")
        self._preview_worker.start()

    def _cancel_silero_preview(self):
        _cancel_silero_preview(self._silero_preview)
        if self._preview_busy:
            self._stop_preview.setEnabled(False)
            self._preview_status.setText(tr("Остановка прослушивания…", "Stopping preview…"))

    def closeEvent(self, event):
        self._cancel_silero_preview()
        super().closeEvent(event)

    def _silero_preview_done(self, error):
        self._silero_preview[0] = None
        self._preview_busy = False
        self._stop_preview.setEnabled(False)
        self._update_actions()
        self._preview_status.setText(
            tr("Прослушивание: {0}", "Preview: {0}").format(error)
            if error
            else tr("Прослушивание завершено.", "Preview finished.")
        )
