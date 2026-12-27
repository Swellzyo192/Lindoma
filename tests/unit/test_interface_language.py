"""The language choice, the text helpers and the first size of a window."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtCore import QLocale
from PyQt6.QtWidgets import QWidget

from lindoma.ui import i18n
from lindoma.ui.appearance import AppearanceSection
from lindoma.ui.speed_control import rate_text
from lindoma.ui.theme import theme_manager
from lindoma.ui.window_geometry import fit_initial

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("system", "saved", "expected"),
    [
        ("ru", {}, "ru"),
        ("en", {}, "en"),
        ("ru", {"interface_language": "en"}, "en"),
        ("en", {"interface_language": "ru"}, "ru"),
        ("en", {"interface_language": "de"}, "en"),
    ],
)
def test_saved_choice_wins_over_the_system(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    saved: dict[str, str],
    expected: str,
) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(saved), encoding="utf-8")
    monkeypatch.setattr(i18n, "system_language", lambda: system)
    i18n.configure(path)
    assert i18n.language() == expected
    assert i18n.tr("да", "yes") == ("да" if expected == "ru" else "yes")


@pytest.mark.parametrize(
    ("tags", "expected"), [(["ru-RU", "en-US"], "ru"), (["en-GB", "ru-RU"], "en"), (["de"], "en")]
)
def test_system_language_is_the_first_preference(
    monkeypatch: pytest.MonkeyPatch, tags: list[str], expected: str
) -> None:
    monkeypatch.undo()

    def _tags(_locale: QLocale) -> list[str]:
        return tags

    monkeypatch.setattr(QLocale, "uiLanguages", _tags)
    assert i18n.system_language() == expected


def test_language_is_saved_for_the_next_start(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"voice": 1}', encoding="utf-8")
    i18n.configure(path)
    theme_manager().load(path)
    section = AppearanceSection()
    section.language.setCurrentIndex(section.language.findData("en"))
    assert json.loads(path.read_text(encoding="utf-8")) == {"voice": 1, "interface_language": "en"}
    assert i18n.language() == "ru"
    i18n.configure(path)
    assert i18n.language() == "en"
    theme_manager().load(None)


def test_rate_uses_the_decimal_mark_of_the_language(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert rate_text(150) == "1,50× (150%)"
    monkeypatch.setattr(i18n, "system_language", lambda: "en")
    i18n.configure(tmp_path / "absent.json")
    assert rate_text(150) == "1.50× (150%)"


def test_window_never_starts_larger_than_the_screen() -> None:
    window = QWidget()
    fit_initial(window, 10_000, 10_000)
    screen = window.screen()
    assert screen is not None
    area = screen.availableGeometry()
    assert window.width() < area.width()
    assert window.height() < area.height()
    fit_initial(window, 300, 200)
    assert (window.width(), window.height()) == (300, 200)
