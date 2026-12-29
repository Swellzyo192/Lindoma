"""The settings window: a list of sections, each built when it is first opened."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from lindoma import __version__
from lindoma.build_info import build_commit
from lindoma.ui.appearance import AppearanceSection
from lindoma.ui.cards import label, name_widget
from lindoma.ui.connections_section import ConnectionsSection
from lindoma.ui.diagnostics_section import DiagnosticsSection
from lindoma.ui.effect_section import EffectSection
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.i18n import tr
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.performance_section import PerformanceSection
from lindoma.ui.pronunciation_section import PronunciationSection
from lindoma.ui.settings_search import SearchTarget, SettingsSearch
from lindoma.ui.window_geometry import fit_initial

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.ui.simple_mode import SimpleModeWindow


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
    name_widget(button, "settings-audio-output")
    button.clicked.connect(lambda: dialog.leave_for(dialog.session.show_audio))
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


class SettingsDialog(QDialog):
    """Settings of the application; those of the session stay on the stream page."""

    def __init__(
        self, session: SimpleModeWindow, show_stream: Callable[[], None], parent: QWidget
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._show_stream = show_stream
        self.setWindowTitle(tr("Настройки · Lindoma", "Settings · Lindoma"))
        self.setMinimumWidth(460)
        fit_initial(self, 720, 520)
        self.section_list = QListWidget()
        self.section_list.setAccessibleName(tr("Раздел настроек", "Settings section"))
        self.section_list.setFixedWidth(156)
        self.pages = QStackedWidget()
        for ru, en, build in SECTIONS:
            self.section_list.addItem(tr(ru, en))
            self.pages.addWidget(LazyPage(partial(build, self)))
        self.book = QStackedWidget()
        self.book.addWidget(self.pages)
        self.search = SettingsSearch(
            self,
            tuple((ru, en) for ru, en, _build in SECTIONS),
            self._visit,
            self.book.setCurrentIndex,
        )
        self.book.addWidget(self.search.results)
        self.section_list.currentRowChanged.connect(self._select_section)
        self.section_list.itemClicked.connect(self.search.field.clear)
        self.section_list.setCurrentRow(0)
        self._layout_window()

    def _layout_window(self) -> None:
        close = QPushButton(tr("Закрыть", "Close"))
        close.clicked.connect(self.close)
        content = QHBoxLayout()
        content.addWidget(self.section_list)
        detail = QVBoxLayout()
        detail.addWidget(self.search.field)
        detail.addWidget(self.book, 1)
        content.addLayout(detail, 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addLayout(content, 1)
        layout.addLayout(buttons)

    def _select_section(self, row: int) -> None:
        self.search.field.clear()
        self.pages.setCurrentIndex(row)

    def _visit(self, target: SearchTarget) -> None:
        self.section_list.setCurrentRow(target.section)
        page = self.pages.currentWidget()
        if not isinstance(page, LazyPage):
            return
        page.ensure_built()
        widget = page.widget()
        if widget is None:
            return
        control = target.resolve(widget)
        if control is not None:
            page.ensureWidgetVisible(control)
            if control.isEnabled() and control.focusPolicy() != Qt.FocusPolicy.NoFocus:
                control.setFocus(Qt.FocusReason.ShortcutFocusReason)
                return
        self.section_list.setFocus()

    def leave_for(self, show_control: Callable[[], None]) -> None:
        """Close the settings and show a control of the stream page."""
        self.close()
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
    ("Диагностика", "Diagnostics", lambda _dialog: DiagnosticsSection()),
    ("О программе", "About", _about),
)
