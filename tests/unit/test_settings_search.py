"""Settings search reaches the real old sections, without building or editing other pages."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from lindoma.core.language import tr, use_language
from lindoma.core.message_filters import load_filter_settings
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.performance_section import PerformanceSection
from lindoma.ui.settings_dialog import SECTIONS, SettingsDialog
from lindoma.ui.simple_mode import SimpleModeWindow

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from PyQt6.QtCore import QPoint

_key = cast("Callable[[QWidget, Qt.Key], None]", QTest.keyClick)
_mouse = cast(
    "Callable[[QWidget, Qt.MouseButton, Qt.KeyboardModifier, QPoint], None]", QTest.mouseClick
)


@pytest.fixture(params=["ru", "en"])
def dialog(request: pytest.FixtureRequest) -> Iterator[SettingsDialog]:
    use_language(str(request.param))
    owner = QWidget()
    session = SimpleModeWindow(MagicMock(running=False), parent=owner)
    settings = SettingsDialog(session, session.show, owner)
    settings.show()
    settings.activateWindow()
    QApplication.processEvents()
    yield settings
    settings.close()
    session.close()


def _page(dialog: SettingsDialog, row: int) -> LazyPage:
    page = dialog.pages.widget(row)
    assert isinstance(page, LazyPage)
    return page


def test_search_builds_only_the_selected_existing_section(dialog: SettingsDialog) -> None:
    assert len(SECTIONS) == 9
    assert [row for row in range(len(SECTIONS)) if _page(dialog, row).widget()] == [0]
    result = dialog.search
    result.field.setFocus()
    result.field.setText("MESSAGES IN THE QUEUE")
    item = result.results.item(0)
    assert item is not None
    assert item.text() == tr(
        "Сообщений в очереди\nПроизводительность", "Messages in the queue\nPerformance"
    )
    assert [row for row in range(len(SECTIONS)) if _page(dialog, row).widget()] == [0]
    _key(result.field, Qt.Key.Key_Return)
    QApplication.processEvents()
    assert dialog.section_list.currentRow() == 6
    section = _page(dialog, 6).widget()
    assert isinstance(section, PerformanceSection)
    assert QApplication.focusWidget() is section.size_limit
    assert [row for row in range(len(SECTIONS)) if _page(dialog, row).widget()] == [0, 6]
    assert not result.field.text()


def test_bilingual_prefix_and_keyboard_navigation(dialog: SettingsDialog) -> None:
    result = dialog.search
    result.field.setText("громк")
    item = result.results.item(0)
    assert item is not None
    assert item.text() == tr("Настроить вывод звука\nЗвук", "Set up the audio output\nAudio")
    result.field.setFocus()
    _key(result.field, Qt.Key.Key_Down)
    assert result.results.hasFocus()
    _key(result.results, Qt.Key.Key_Return)
    QApplication.processEvents()
    assert dialog.section_list.currentRow() == 3
    target = _page(dialog, 3).findChild(QWidget, "settings-audio-output")
    assert target is not None
    assert QApplication.focusWidget() is target
    assert dialog.isVisible()


def test_clear_escape_and_no_match_preserve_a_draft(dialog: SettingsDialog) -> None:
    dialog.section_list.setCurrentRow(2)
    filters = _page(dialog, 2).widget()
    assert isinstance(filters, FiltersSection)
    filters.words.setPlainText("neutral-private-draft")
    result = dialog.search
    result.field.setText("neutral-private-draft")
    item = result.results.item(0)
    assert item is not None
    assert item.text() == tr("Ничего не найдено", "No settings found")
    _key(result.field, Qt.Key.Key_Return)
    assert dialog.isVisible()
    assert result.field.text() == "neutral-private-draft"
    _key(result.field, Qt.Key.Key_Escape)
    assert not result.field.text()
    assert dialog.section_list.currentRow() == 2
    assert dialog.isVisible()
    assert filters.words.toPlainText() == "neutral-private-draft"
    assert not load_filter_settings().swear_words
    result.field.setText("theme")
    result.field.clear()
    assert dialog.section_list.currentRow() == 2
    result.field.setText("queue")
    assert filters.words.toPlainText() == "neutral-private-draft"
    dialog.section_list.setCurrentRow(0)
    assert not result.field.text()
    dialog.section_list.setCurrentRow(2)
    assert _page(dialog, 2).widget() is filters
    assert filters.words.toPlainText() == "neutral-private-draft"


def test_search_click_does_not_activate_the_setting(dialog: SettingsDialog) -> None:
    result = dialog.search
    result.field.setText("theme")
    item = result.results.item(0)
    assert item is not None
    assert item.text() == tr("Тема\nОформление", "Theme\nAppearance")
    viewport = result.results.viewport()
    assert viewport is not None
    _mouse(
        viewport,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        result.results.visualItemRect(item).center(),
    )
    QApplication.processEvents()
    assert dialog.isVisible()
    section = _page(dialog, 0).widget()
    assert section is not None
    control = section.findChild(QWidget, "appearance-mode")
    assert control is not None
    assert QApplication.focusWidget() is control


def test_every_indexed_target_reaches_its_existing_control(dialog: SettingsDialog) -> None:
    result = dialog.search
    seen: set[tuple[int, str]] = set()
    for target in result.targets():
        identity = (target.section, target.control)
        assert identity not in seen
        seen.add(identity)
        result.field.setText(tr(target.ru, target.en))
        row = result._matches.index(target)
        result.results.setCurrentRow(row)
        _key(result.results, Qt.Key.Key_Return)
        QApplication.processEvents()
        assert dialog.section_list.currentRow() == target.section
        widget = _page(dialog, target.section).widget()
        assert widget is not None
        control = target.resolve(widget)
        assert control is not None
        assert control.isVisibleTo(widget)
        if control.isEnabled() and control.focusPolicy() != Qt.FocusPolicy.NoFocus:
            assert QApplication.focusWidget() is control
    assert not load_filter_settings().swear_words


def test_renamed_page_label_is_the_search_title_and_focus_target(
    dialog: SettingsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lindoma.ui import performance_section

    names = ("Число ожидающих фраз", "Pending phrase count")
    monkeypatch.setitem(performance_section.QUEUE_TITLES, "size_limit", names)
    assert _page(dialog, 6).widget() is None
    result = dialog.search
    result.field.setText("Messages in the queue")
    assert not result._matches
    for query in (*names, "capacity"):
        result.field.setText(query)
        item = result.results.item(0)
        assert item is not None
        assert item.text().splitlines()[0] == tr(*names)
    assert _page(dialog, 6).widget() is None
    _key(result.field, Qt.Key.Key_Return)
    QApplication.processEvents()
    section = _page(dialog, 6).widget()
    assert isinstance(section, PerformanceSection)
    assert section.size_limit.accessibleName() == tr(*names)
    assert QApplication.focusWidget() is section.size_limit


def test_connections_search_uses_the_actual_youtube_button_text(dialog: SettingsDialog) -> None:
    from lindoma.ui.connections_section import ConnectionsSection

    result = dialog.search
    assert _page(dialog, 1).widget() is None
    for query in ("Указать эфир", "Enter a stream"):
        result.field.setText(query)
        item = result.results.item(0)
        assert item is not None
        assert item.text().splitlines()[0] == tr("Указать эфир", "Enter a stream")
    _key(result.field, Qt.Key.Key_Return)
    QApplication.processEvents()
    page = _page(dialog, 1).widget()
    assert isinstance(page, ConnectionsSection)
    assert page.youtube_button.text() == tr("Указать эфир", "Enter a stream")
    assert QApplication.focusWidget() is page.youtube_button
