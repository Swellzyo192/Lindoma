"""Language of the desktop interface; a saved choice takes effect on the next start."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator

from lindoma.core.settings_store import read_settings, update_settings

if TYPE_CHECKING:
    from pathlib import Path

SYSTEM = "system"
LANGUAGES = ("ru", "en")
_KEY = "interface_language"


@dataclass
class _State:
    path: Path | None = None
    choice: str = SYSTEM
    active: str = ""
    # Qt does not keep a reference to an installed translator.
    qt_texts: QTranslator | None = None


_STATE = _State()


def system_language() -> str:
    """Return Russian on a Russian system and English on any other."""
    tags = QLocale.system().uiLanguages() or [QLocale.system().name()]
    return "ru" if tags[0].lower().replace("_", "-").split("-")[0] == "ru" else "en"


def language() -> str:
    return _STATE.active or system_language()


def tr(ru: str, en: str) -> str:
    """Pick the text of the current language. Do not call it at import time."""
    return ru if language() == "ru" else en


def preference() -> str:
    """Return the saved choice: "ru", "en" or "system"."""
    return _STATE.choice


def configure(settings_path: Path | None) -> None:
    """Load the saved choice and translate the texts of Qt's own dialogs."""
    saved = read_settings(settings_path).get(_KEY) if settings_path is not None else None
    _STATE.path = settings_path
    _STATE.choice = saved if saved in LANGUAGES else SYSTEM
    _STATE.active = system_language() if _STATE.choice == SYSTEM else _STATE.choice
    if _STATE.qt_texts is not None:
        QCoreApplication.removeTranslator(_STATE.qt_texts)
        _STATE.qt_texts = None
    translator = QTranslator()
    directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if _STATE.active == "ru" and translator.load("qtbase_ru", directory):
        QCoreApplication.installTranslator(translator)
        _STATE.qt_texts = translator


def save_preference(choice: str) -> None:
    if choice not in (SYSTEM, *LANGUAGES):
        message = f"Unknown interface language: {choice}"
        raise ValueError(message)
    if _STATE.path is not None:
        update_settings(_STATE.path, lambda data: data.update({_KEY: choice}))
    _STATE.choice = choice
