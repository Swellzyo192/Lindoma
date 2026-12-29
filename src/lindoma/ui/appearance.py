"""The settings section with the theme and the language of the interface."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import QSignalBlocker
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import QComboBox, QFormLayout, QPushButton, QVBoxLayout, QWidget

from lindoma.core.settings_store import SettingsFormatError
from lindoma.ui import i18n
from lindoma.ui.cards import label, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.settings_search import search_terms
from lindoma.ui.theme import ACCENTS, MODES, Appearance, palette_for, theme_manager

if TYPE_CHECKING:
    from collections.abc import Callable

_SWATCH = 16


def _save_error(error: OSError) -> str:
    if isinstance(error, SettingsFormatError):
        return tr(
            "Файл настроек повреждён и не изменён. "
            "Сохраните его копию и восстановите корректный JSON.",
            "The settings file is damaged and was not changed. "
            "Keep a copy of it and restore valid JSON.",
        )
    if isinstance(error, TimeoutError):
        return tr(
            "Файл настроек занят. Повторите изменение через несколько секунд.",
            "The settings file is busy. Try again in a few seconds.",
        )
    return tr(
        "Не удалось сохранить настройки. Проверьте права на папку настроек.",
        "Could not save the settings. Check the permissions of the settings folder.",
    )


class AppearanceSection(QWidget):
    """Applies and saves every change at once."""

    def __init__(self) -> None:
        super().__init__()
        self.manager = theme_manager()
        self.mode = QComboBox()
        name_widget(self.mode, "appearance-mode")
        for key, names in MODES.items():
            self.mode.addItem(tr(*names), key)
        self.accent = QComboBox()
        name_widget(self.accent, "appearance-accent")
        for key, names in ACCENTS.items():
            self.accent.addItem(tr(*names), key)
        self.language = QComboBox()
        name_widget(self.language, "interface-language")
        self.language.addItem(tr("Как в системе", "Same as the system"), i18n.SYSTEM)
        self.language.addItem("Русский", "ru")
        self.language.addItem("English", "en")
        self.reset = QPushButton(tr("Вернуть по умолчанию", "Reset to default"))
        self.reset.setToolTip(tr("Ночная тема и мятный акцент", "Dark theme with a mint accent"))
        self.error = label("", "error")
        self.error.hide()
        self._setup_layout()
        search_terms(self.mode, "тема тёмная светлая ночная дневная theme dark light")
        search_terms(self.accent, "цвет акцента палитра accent color colour palette")
        search_terms(self.language, "язык интерфейса локализация interface language locale")
        self.manager.changed.connect(self.sync)
        self.sync()
        self.reset.clicked.connect(self._reset_theme)
        self.mode.currentIndexChanged.connect(self._save_theme)
        self.accent.currentIndexChanged.connect(self._save_theme)
        self.language.currentIndexChanged.connect(self._save_language)

    def _setup_layout(self) -> None:
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(tr("&Тема", "&Theme"), self.mode)
        form.addRow(tr("&Цвет акцента", "&Accent color"), self.accent)
        form.addRow("", self.reset)
        form.addRow(tr("&Язык интерфейса", "Interface &language"), self.language)
        note = tr(
            "Тема меняется сразу, язык — при следующем запуске Lindoma.",
            "The theme changes at once, the language on the next start of Lindoma.",
        )
        layout = QVBoxLayout(self)
        layout.addWidget(label(note, "muted"))
        layout.addLayout(form)
        layout.addWidget(self.error)
        layout.addStretch()

    def sync(self) -> None:
        choice = self.manager.active
        with (
            QSignalBlocker(self.mode),
            QSignalBlocker(self.accent),
            QSignalBlocker(self.language),
        ):
            self.mode.setCurrentIndex(self.mode.findData(choice.mode))
            self.accent.setCurrentIndex(self.accent.findData(choice.accent))
            self.language.setCurrentIndex(self.language.findData(i18n.preference()))
        for row, key in enumerate(ACCENTS):
            swatch = QPixmap(_SWATCH, _SWATCH)
            swatch.fill(QColor(palette_for(Appearance(choice.mode, key)).ACCENT))
            self.accent.setItemIcon(row, QIcon(swatch))
        self.reset.setEnabled(choice != Appearance())

    def _reset_theme(self) -> None:
        self._try(lambda: self.manager.save(Appearance()))

    def _save_theme(self) -> None:
        choice = Appearance(str(self.mode.currentData()), str(self.accent.currentData()))
        self._try(lambda: self.manager.save(choice))

    def _save_language(self) -> None:
        choice = str(self.language.currentData())
        self._try(lambda: i18n.save_preference(choice))

    def _try(self, save: Callable[[], None]) -> None:
        try:
            save()
        except OSError as error:
            self.error.setText(_save_error(error))
            self.error.show()
            self.sync()
        else:
            self.error.hide()
