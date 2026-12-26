"""Desktop UI language. Changing the saved choice never interrupts a live session."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator
from PyQt6 import sip

from lindoma.core.settings_store import read_settings, update_settings

_active = None
_choice = "system"
_translator = None
_path = None


def system_language() -> str:
    tags = QLocale.system().uiLanguages()
    tag = tags[0] if tags else QLocale.system().name()
    return "ru" if tag.lower().replace("_", "-").split("-")[0] == "ru" else "en"


def language() -> str:
    return _active or system_language()


def tr(ru: str, en: str) -> str:
    return ru if language() == "ru" else en


def preference() -> str:
    return _choice


def configure(settings_path: Path | None=None) -> str:
    global _active, _choice, _path, _translator
    _path = settings_path
    data = read_settings(settings_path) if settings_path is not None else {}
    choice = data.get("interface_language")
    _choice = choice if choice in ("ru", "en") else "system"
    _active = system_language() if _choice == "system" else _choice
    app = QCoreApplication.instance()
    if app is not None:
        if _translator is not None and not sip.isdeleted(_translator):
            # A previous QApplication may have been destroyed in an embedded
            # or restarted desktop; never pass a deleted SIP wrapper to Qt.
            app.removeTranslator(_translator)
            _translator.deleteLater()
        _translator = QTranslator(app)
        directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if _active == "ru" and _translator.load("qtbase_ru", directory):
            app.installTranslator(_translator)
    return _active


def save_preference(choice: str) -> None:
    global _choice
    if choice not in ("system", "en", "ru"):
        raise ValueError("Invalid UI language")
    if _path is None:
        raise OSError("No settings profile")
    update_settings(_path, lambda data: data.update(interface_language=choice))
    _choice = choice
