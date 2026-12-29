"""The settings window: a list of sections, each built when it is first opened."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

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

    def __init__(
        self, session: SimpleModeWindow, show_stream: Callable[[], None], parent: QWidget
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._show_stream = show_stream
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
