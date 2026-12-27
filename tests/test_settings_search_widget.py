"""Search-field results navigation, without constructing any settings editors."""

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QToolButton, QVBoxLayout, QWidget

from lindoma.ui import i18n
from lindoma.ui.settings_search import SettingsSearch
from lindoma.ui.settings_search_index import SearchEntry
from lindoma.ui.theme import Appearance, theme_manager


@pytest.fixture
def search_ui():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    layout = QVBoxLayout(window)
    search = SettingsSearch(window)
    layout.addWidget(search)
    layout.addWidget(search.results)
    window.resize(290, 320)
    window.show()
    search.results.show()
    app.processEvents()
    yield search
    window.close()


def result(key, ru, en):
    return SearchEntry(
        key=key, category="voice", card="effects", target=key,
        title_ru=ru, title_en=en,
        path_ru="Голос и звук · Голосовые эффекты",
        path_en="Voice and sound · Voice effects", terms=(),
    )


def test_real_search_field_keyboard_click_and_clear(search_ui):
    s = search_ui
    assert s.field.objectName() == "settings-search-field"
    entries = (result("one", "Первый", "First"), result("two", "Второй", "Second"),
               result("three", "Третий", "Third"))
    queries, choices = [], []
    s.query_changed.connect(queries.append)
    s.chosen.connect(choices.append)
    s.query_changed.connect(lambda text: s.show_results(entries if text else ()))

    s.field.setFocus()
    QTest.keyClicks(s.field, "voice")
    assert queries[-1] == "voice"
    assert s.listing.count() == 3 and s.listing.currentRow() == 0
    QTest.keyClick(s.field, Qt.Key.Key_Down)
    assert s.listing.currentRow() == 1
    QTest.keyClick(s.field, Qt.Key.Key_Return)
    assert choices == [entries[1]]
    QTest.keyClick(s.field, Qt.Key.Key_Up)
    assert s.listing.currentRow() == 0
    s.listing.setFocus()
    QTest.keyClick(s.listing, Qt.Key.Key_Down)
    assert s.listing.currentRow() == 1
    QTest.keyClick(s.listing, Qt.Key.Key_Enter)
    assert choices == [entries[1], entries[1]]

    target = s.listing.item(2)
    s.listing.scrollToItem(target)
    QApplication.processEvents()
    QTest.mouseClick(s.listing.viewport(), Qt.MouseButton.LeftButton,
                     pos=s.listing.visualItemRect(target).center())
    assert choices == [entries[1], entries[1], entries[2]]
    assert QApplication.activeModalWidget() is None
    QTest.keyClick(s.listing, Qt.Key.Key_Escape)
    assert s.field.text() == "" and queries[-1] == ""
    assert s.listing.count() == 0

    QTest.keyClicks(s.field, "voice")
    QApplication.processEvents()
    clear = [b for b in s.field.findChildren(QToolButton)
             if b.isVisible() and b.mapTo(s.field, QPoint()).x() > s.field.width() // 2]
    assert len(clear) == 1
    QTest.mouseClick(clear[0], Qt.MouseButton.LeftButton)
    assert s.field.text() == "" and queries[-1] == ""
    assert len(choices) == 3
    s.field.setText("a" * 100)
    assert len(s.field.text()) == 80
    s.clear()
    assert queries[-1] == ""


@pytest.mark.parametrize("locale", ["ru", "en"])
@pytest.mark.parametrize("mode", ["dark", "light"])
def test_localized_wrapped_results_and_no_results(search_ui, monkeypatch, locale, mode):
    # Rebuild the search widget after setting the locale so placeholder,
    # accessibility and no-results labels use that locale too.
    monkeypatch.setattr(i18n, "_active", locale)
    window = search_ui.parentWidget()
    layout = window.layout()
    search_ui.hide()
    search_ui.results.hide()
    s = SettingsSearch(window)
    layout.addWidget(s)
    layout.addWidget(s.results)
    s.show()
    s.results.show()
    manager = theme_manager()
    original = manager.active
    manager.apply(Appearance(mode, "mint"))
    try:
        s.refresh_icon()
        assert not s.search_icon.icon().isNull()
        assert s.field.placeholderText() == ("Поиск по настройкам" if locale == "ru" else "Search settings")
        assert s.field.accessibleName() == s.field.placeholderText()
        entry = result("long", "Длинное название настройки произвольной длины", "Long settings title with enough words to wrap")
        s.field.setText("fixture")
        s.show_results([entry])
        QApplication.processEvents()
        item = s.listing.item(0)
        assert item.text().startswith(entry.title_ru if locale == "ru" else entry.title_en)
        assert item.text().endswith(entry.path_ru if locale == "ru" else entry.path_en)
        assert s.listing.visualItemRect(item).height() > 44
        assert s.listing.horizontalScrollBar().maximum() == 0
        received = []
        s.chosen.connect(received.append)
        s.show_results([])
        assert s.no_results.isVisible() and not s.listing.isVisible()
        assert s.no_results.text().startswith("Нет совпадений" if locale == "ru" else "No matches")
        QTest.keyClick(s.field, Qt.Key.Key_Return)
        assert not received
        s.clear()
        assert not s.field.text()
    finally:
        manager.apply(original)
