"""Search aliases locate live controls without a static list of available settings."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QWidget

from lindoma.core.language import tr, use_language
from lindoma.ui.connections_section import ConnectionsSection
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.settings_dialog import GROUPS, SettingsDialog
from lindoma.ui.simple_mode import SimpleModeWindow
from lindoma.ui.theme import Appearance, theme_manager

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_mouse = cast(
    "Callable[[QWidget, Qt.MouseButton, Qt.KeyboardModifier, QPoint], None]",
    QTest.mouseClick,
)


@pytest.fixture(params=["ru", "en"])
def narrow_window(request: pytest.FixtureRequest) -> Iterator[SettingsDialog]:
    use_language(str(request.param))
    manager = theme_manager()
    original = manager.active
    manager.apply(Appearance("dark", "mint"))
    owner = QWidget()
    session = SimpleModeWindow(MagicMock(running=False), parent=owner)
    dialog = SettingsDialog(session, session.show, owner)
    dialog.resize(520, 510)
    dialog.show()
    QApplication.processEvents()
    try:
        yield dialog
    finally:
        dialog.discard_unsaved_changes()
        dialog.close()
        manager.apply(original)


@pytest.mark.parametrize(
    ("query", "ru", "en", "group"),
    [
        ("OAuth", "Войти в Twitch", "Sign in to Twitch", 1),
        ("TTL", "Пропускать старше, с", "Skip older than, s", 1),
        ("наушники", "Настроить вывод звука", "Set up the audio output", 2),
        ("palette", "Цвет акцента", "Accent color", 0),
        ("тёмная", "Тема", "Theme", 0),
        ("dark", "Тема", "Theme", 0),
        ("headphones", "Настроить вывод звука", "Set up the audio output", 2),
        ("cooldown", "Пауза на зрителя, с", "Pause per viewer, s", 1),
        ("voice volume", "Настроить вывод звука", "Set up the audio output", 2),
        ("locale", "Язык интерфейса", "Interface language", 0),
        ("queue capacity", "Сообщений в очереди", "Messages in the queue", 3),
        ("JSONL", "Сохранить отчёт…", "Save a report…", 4),
    ],
)
def test_alias_navigates_to_actual_control(
    narrow_window: SettingsDialog, query: str, ru: str, en: str, group: int
) -> None:
    window = narrow_window
    prior_page = window.section_list.currentRow()
    window.search.field.setText(query)
    QApplication.processEvents()
    results = window.search.results
    assert results.isVisible()
    assert len(window.search._matches) == 1
    target = window.search._matches[0]
    assert target.name == tr(ru, en)
    assert target.group == group
    assert window.section_list.currentRow() == prior_page

    result = results.item(0)
    assert result is not None
    viewport = results.viewport()
    assert viewport is not None
    _mouse(
        viewport,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        results.visualItemRect(result).center(),
    )
    QApplication.processEvents()
    assert window.isVisible()
    assert window.split.isVisible()
    assert not window.search.field.text()
    assert window.section_list.currentRow() == group
    assert target.control.isVisible()
    assert target.control.hasFocus()
    page = window.pages.currentWidget()
    assert isinstance(page, LazyPage)
    bar = page.horizontalScrollBar()
    assert bar is not None
    assert bar.maximum() == 0
    assert window.width() == 520


def test_aliases_do_not_find_removed_or_user_defined_values(narrow_window: SettingsDialog) -> None:
    window = narrow_window
    for query in (
        "CUDA",
        "offline mode",
        "автономный режим",
        "OAuth palette",
        "fictional-settings",
    ):
        window.search.field.setText(query)
        assert not window.search._matches

    filters = window.findChild(FiltersSection)
    assert filters is not None
    filters.words.setPlainText("secret-fixture")
    filters.links.setCurrentIndex(filters.links.findData("replace"))
    window.search.field.setText("secret-fixture")
    assert not window.search._matches
    assert filters.words.toPlainText() == "secret-fixture"


def test_aliases_keep_compact_navigation_and_full_names(narrow_window: SettingsDialog) -> None:
    window = narrow_window
    window.resize(460, 510)
    QApplication.processEvents()
    assert window.section_list.compact
    window.search.field.setText("palette")
    assert len(window.search._matches) == 1
    target = window.search._matches[0].control
    assert isinstance(target, QComboBox)
    window.search._activate()
    assert target.hasFocus()
    assert window.section_list.compact
    for row in range(len(GROUPS)):
        window.section_list.setCurrentRow(row)
        QApplication.processEvents()
        item = window.section_list.item(row)
        assert item is not None
        assert item.text() == ""
        assert item.data(Qt.ItemDataRole.AccessibleTextRole) == window.section_list.names[row]
        page = window.pages.currentWidget()
        assert isinstance(page, LazyPage)
        bar = page.horizontalScrollBar()
        assert bar is not None
        assert bar.maximum() == 0


def test_oauth_alias_follows_account_button_state(narrow_window: SettingsDialog) -> None:
    window = narrow_window
    window.section_list.setCurrentRow(1)
    connections = window.findChild(ConnectionsSection)
    assert connections is not None
    connections.twitch_button.setText(tr("Сменить аккаунт", "Change account"))
    window.search.field.setText("OAuth")
    assert len(window.search._matches) == 1
    target = window.search._matches[0]
    assert target.control is connections.twitch_button
    assert target.name == connections.twitch_button.text()
    window.search.field.clear()
    connections.twitch_button.hide()
    window.search.field.setText("OAuth")
    assert not window.search._matches
