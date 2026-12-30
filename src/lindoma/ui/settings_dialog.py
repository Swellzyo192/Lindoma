"""The settings window: a list of sections, each built when it is first opened."""

from __future__ import annotations

from dataclasses import dataclass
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
from lindoma.ui.appearance import APPEARANCE_TITLES, AppearanceSection
from lindoma.ui.cards import label, name_widget
from lindoma.ui.connections_section import CONNECTION_TITLES, ConnectionsSection
from lindoma.ui.diagnostics_section import DIAGNOSTIC_TITLES, DiagnosticsSection
from lindoma.ui.effect_section import EFFECT_TITLES, EffectSection
from lindoma.ui.filters_section import FILTER_TITLES, FiltersSection
from lindoma.ui.hotkey_card import HOTKEY_TITLES, HotkeyCard
from lindoma.ui.i18n import tr
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.performance_section import QUEUE_TITLES, PerformanceSection
from lindoma.ui.pronunciation_section import PRONUNCIATION_TITLES, PronunciationSection
from lindoma.ui.settings_search import SearchTarget, SettingsSearch
from lindoma.ui.window_geometry import fit_initial

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from lindoma.ui.simple_mode import SimpleModeWindow
    from lindoma.ui.stream_hotkeys import StreamHotkeys


AUDIO_TITLES: dict[str, tuple[str, str]] = {
    **HOTKEY_TITLES,
    "settings-audio-output": ("Настроить вывод звука", "Set up the audio output"),
}

_ABOUT_HEADING = f"Lindoma {__version__}"
_ABOUT_TITLES = {"": (_ABOUT_HEADING, _ABOUT_HEADING)}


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
    button = QPushButton(tr(*AUDIO_TITLES["settings-audio-output"]))
    name_widget(button, "settings-audio-output")
    button.clicked.connect(lambda: dialog.leave_for(dialog.session.show_audio))
    layout.addWidget(label(text, "muted"))
    layout.addWidget(button)
    layout.addWidget(HotkeyCard(dialog.hotkeys))
    layout.addStretch()
    return page


def _about(_dialog: SettingsDialog) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    text = tr("Озвучка чата Twitch и YouTube", "Reads Twitch and YouTube chat aloud")
    layout.addWidget(label(_ABOUT_HEADING, "heading"))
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
        self,
        session: SimpleModeWindow,
        show_stream: Callable[[], None],
        parent: QWidget,
        *,
        hotkeys: StreamHotkeys | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self.hotkeys = hotkeys
        self._show_stream = show_stream
        self.setWindowTitle(tr("Настройки · Lindoma", "Settings · Lindoma"))
        self.setMinimumWidth(460)
        fit_initial(self, 720, 520)
        self.section_list = QListWidget()
        self.section_list.setAccessibleName(tr("Раздел настроек", "Settings section"))
        self.section_list.setFixedWidth(156)
        self.pages = QStackedWidget()
        for section in SECTIONS:
            self.section_list.addItem(tr(*section.names))
            self.pages.addWidget(LazyPage(partial(section.build, self)))
        self.book = QStackedWidget()
        self.book.addWidget(self.pages)
        self.search = SettingsSearch(
            self,
            SECTIONS,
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


@dataclass(frozen=True)
class Section:
    names: tuple[str, str]
    build: Callable[[SettingsDialog], QWidget]
    titles: Mapping[str, tuple[str, str]]


SECTIONS = (
    Section(("Оформление", "Appearance"), lambda _dialog: AppearanceSection(), APPEARANCE_TITLES),
    Section(("Подключения", "Connections"), _connections, CONNECTION_TITLES),
    Section(("Фильтры чата", "Chat filters"), lambda _dialog: FiltersSection(), FILTER_TITLES),
    Section(("Звук", "Audio"), _audio, AUDIO_TITLES),
    Section(
        ("Произношение", "Pronunciation"),
        lambda _dialog: PronunciationSection(),
        PRONUNCIATION_TITLES,
    ),
    Section(("Эффект голоса", "Voice effect"), lambda _dialog: EffectSection(), EFFECT_TITLES),
    Section(
        ("Производительность", "Performance"), lambda _dialog: PerformanceSection(), QUEUE_TITLES
    ),
    Section(
        ("Диагностика", "Diagnostics"), lambda _dialog: DiagnosticsSection(), DIAGNOSTIC_TITLES
    ),
    Section(("О программе", "About"), _about, _ABOUT_TITLES),
)
