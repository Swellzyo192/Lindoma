"""The settings window: a list of sections, each built when it is first opened."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Protocol, cast

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma import __version__
from lindoma.build_info import build_commit
from lindoma.ui.appearance import AppearanceSection
from lindoma.ui.cards import label
from lindoma.ui.connections_section import ConnectionsSection
from lindoma.ui.diagnostics_section import DiagnosticsSection
from lindoma.ui.effect_section import EffectSection
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.i18n import tr
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.performance_section import PerformanceSection
from lindoma.ui.pronunciation_section import PronunciationSection
from lindoma.ui.settings_search import SearchTarget, SettingsSearch, search_terms, section_targets
from lindoma.ui.settings_sidebar import SettingsSplit
from lindoma.ui.window_geometry import fit_initial

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from PyQt6.QtGui import QCloseEvent

    from lindoma.ui.simple_mode import SimpleModeWindow


class _EditableSection(Protocol):
    def has_unsaved_changes(self) -> bool: ...
    def discard_changes(self) -> None: ...
    def save(self) -> bool: ...


def _save_section(section: _EditableSection) -> bool:
    save_all = getattr(section, "save_changes", None)
    if callable(save_all):
        return bool(save_all())
    return section.save()


def _connections(dialog: SettingsDialog) -> QWidget:
    session = dialog.session
    return ConnectionsSection(session.twitch, lambda: dialog.leave_for(session.show_youtube))


def _audio(dialog: SettingsDialog) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    text = tr(
        "Устройство вывода и громкость голоса выбираются рядом с кнопкой запуска. "
        "Новое устройство действует со следующего запуска.",
        "The output device and the voice volume are next to the start button. "
        "A new device is used from the next start.",
    )
    button = QPushButton(tr("Настроить вывод звука", "Set up the audio output"))
    button.clicked.connect(lambda: dialog.leave_for(dialog.session.show_audio))
    search_terms(
        button,
        "громкость голоса наушники динамики устройство вывода voice volume headphones "
        "speakers playback device",
    )
    layout.addWidget(label(text, "muted"))
    layout.addWidget(button)
    layout.addStretch()
    return page


def _about(_dialog: SettingsDialog) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    text = tr("Озвучка чата Twitch и YouTube", "Reads Twitch and YouTube chat aloud")
    layout.addWidget(label(f"Lindoma {__version__}", "heading"))
    layout.addWidget(label(text, "muted"))
    if commit := build_commit():
        build = label(tr("Сборка {0}", "Build {0}").format(commit), "muted")
        build.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(build)
    layout.addStretch()
    return page


class SettingsGroup(QWidget):
    """Keep the original section widgets and their independent save actions."""

    def __init__(self, dialog: SettingsDialog, sections: tuple[int, ...]) -> None:
        super().__init__()
        self.sections: list[tuple[str, QWidget]] = []
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        for index in sections:
            ru, en, build = SECTIONS[index]
            title = tr(ru, en)
            layout.addWidget(label(title, "heading"))
            widget = build(dialog)
            self.sections.append((title, widget))
            layout.addWidget(widget)


class SettingsDialog(QDialog):
    """Settings of the application; those of the session stay on the stream page."""

    close_cancelled = pyqtSignal()

    def __init__(
        self, session: SimpleModeWindow, show_stream: Callable[[], None], parent: QWidget
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._show_stream = show_stream
        self._closing_confirmed = False
        self._confirming_close = False
        self.setWindowTitle(tr("Настройки · Lindoma", "Settings · Lindoma"))
        self.setMinimumWidth(460)
        fit_initial(self, 720, 520)
        self.pages = QStackedWidget()
        self.split = SettingsSplit([tr(ru, en) for ru, en, _rows in GROUPS], self.pages)
        self.section_list = self.split.list
        for _ru, _en, sections in GROUPS:
            self.pages.addWidget(LazyPage(partial(SettingsGroup, self, sections)))
        self.section_list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.section_list.setCurrentRow(0)
        self.book = QStackedWidget()
        self.search = SettingsSearch(self, self._targets, self._visit, self.book.setCurrentIndex)
        self.book.addWidget(self.split)
        self.book.addWidget(self.search.results)
        self._layout_window()

    def _layout_window(self) -> None:
        close = QPushButton(tr("Закрыть", "Close"))
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search.field)
        layout.addWidget(self.book, 1)
        layout.addLayout(buttons)

    def _targets(self) -> Iterator[SearchTarget]:
        for row, name in enumerate(self.section_list.names):
            page = self.pages.widget(row)
            if isinstance(page, LazyPage):
                page.ensure_built()
                group = page.widget()
                if isinstance(group, SettingsGroup):
                    for title, section in group.sections:
                        yield from section_targets(row, name, title, section)

    def _visit(self, target: SearchTarget) -> None:
        self.section_list.setCurrentRow(target.group)
        page = self.pages.currentWidget()
        if isinstance(page, LazyPage):
            target.control.setFocus(Qt.FocusReason.ShortcutFocusReason)
            page.ensureWidgetVisible(target.control)

    def _dirty_sections(self) -> list[tuple[int, str, _EditableSection]]:
        dirty: list[tuple[int, str, _EditableSection]] = []
        for row in range(self.pages.count()):
            page = self.pages.widget(row)
            if not isinstance(page, LazyPage):
                continue
            group = page.widget()
            if not isinstance(group, SettingsGroup):
                continue
            for title, section in group.sections:
                checker = getattr(section, "has_unsaved_changes", None)
                if callable(checker) and checker():
                    dirty.append((row, title, cast("_EditableSection", section)))
        return dirty

    def has_unsaved_changes(self) -> bool:
        return bool(self._dirty_sections())

    def discard_unsaved_changes(self) -> None:
        for _row, _title, section in self._dirty_sections():
            section.discard_changes()

    def _ask_unsaved(self, titles: list[str]) -> str:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("Несохранённые настройки", "Unsaved settings"))
        if len(titles) == 1:
            header = tr(
                "Есть несохранённые изменения в разделе «{0}».",
                "There are unsaved changes in “{0}”.",
            ).format(titles[0])
        else:
            header = tr(
                "Есть несохранённые изменения в разделах: {0}.",
                "There are unsaved changes in: {0}.",
            ).format(", ".join(titles))
        prompt = tr("Сохранить их перед закрытием?", "Save them before closing?")
        box.setText(f"{header}\n\n{prompt}")
        save_btn = box.addButton(tr("Сохранить", "Save"), QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton(
            tr("Отбросить", "Discard"), QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = box.addButton(
            tr("Вернуться к редактированию", "Return to editing"),
            QMessageBox.ButtonRole.RejectRole,
        )
        box.setDefaultButton(save_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return "save"
        if clicked is discard_btn:
            return "discard"
        return "cancel"

    @property
    def confirming_close(self) -> bool:
        return self._confirming_close

    def _save_dirty_sections(self) -> bool:
        failed_row: int | None = None
        for row, _title, section in self._dirty_sections():
            if not _save_section(section) and failed_row is None:
                failed_row = row
        if failed_row is not None:
            self.book.setCurrentIndex(0)
            self.section_list.setCurrentRow(failed_row)
            self.close_cancelled.emit()
            return False
        return True

    def _confirm_close(self) -> bool:
        if self._confirming_close:
            return False
        dirty = self._dirty_sections()
        if not dirty:
            return True
        self.show()
        self.raise_()
        self.activateWindow()
        self._confirming_close = True
        try:
            choice = self._ask_unsaved([title for _row, title, _section in dirty])
        finally:
            self._confirming_close = False
        if choice == "cancel":
            self.close_cancelled.emit()
            return False
        if choice == "discard":
            self.discard_unsaved_changes()
            return True
        return self._save_dirty_sections()

    @override
    def reject(self) -> None:
        if self._closing_confirmed or self._confirm_close():
            super().reject()

    @override
    def closeEvent(self, a0: QCloseEvent | None) -> None:
        if not self._confirm_close():
            if a0 is not None:
                a0.ignore()
            return
        self._closing_confirmed = True
        try:
            super().closeEvent(a0)
        finally:
            self._closing_confirmed = False

    def leave_for(self, show_control: Callable[[], None]) -> None:
        """Close the settings and show a control of the stream page."""
        if not self.close():
            return
        self._show_stream()
        show_control()


SECTIONS: tuple[tuple[str, str, Callable[[SettingsDialog], QWidget]], ...] = (
    ("Оформление", "Appearance", lambda _dialog: AppearanceSection()),
    ("Подключения", "Connections", _connections),
    ("Фильтры чата", "Chat filters", lambda _dialog: FiltersSection()),
    ("Звук", "Audio", _audio),
    ("Произношение", "Pronunciation", lambda _dialog: PronunciationSection()),
    ("Эффект голоса", "Voice effect", lambda _dialog: EffectSection()),
    ("Производительность", "Performance", lambda _dialog: PerformanceSection()),
    ("Диагностика", "Diagnostics", lambda dialog: DiagnosticsSection(dialog.session.controller)),
    ("О программе", "About", _about),
)

GROUPS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("Общие", "General", (0,)),
    ("Чат", "Chat", (1, 2)),
    ("Голос и звук", "Voice and audio", (3, 4, 5)),
    ("Производительность", "Performance", (6,)),
    ("Диагностика", "Diagnostics", (7, 8)),
)
