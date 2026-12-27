"""Search uses actual existing settings controls and leaves the desktop usable."""
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QScrollArea, QWidget

from lindoma.core.runtime import SimpleModeController, VoiceOption
from lindoma.ui import i18n
from lindoma.ui.appearance import AppearanceDialog
from lindoma.ui.main_window import MainWindow
from lindoma.ui.settings_search_index import ENTRIES
from lindoma.ui.theme import Appearance, theme_manager


def pump():
    QApplication.processEvents()
    QTest.qWait(1)
    QApplication.processEvents()


def choose(d, key, *, mouse=False):
    row = next(i for i, entry in enumerate(d.search._entries) if entry.key == key)
    d.search.listing.setCurrentRow(row)
    if mouse:
        d.search.listing.scrollToItem(d.search.listing.item(row))
        pump()
        QTest.mouseClick(d.search.listing.viewport(), Qt.MouseButton.LeftButton,
                         pos=d.search.listing.visualItemRect(d.search.listing.item(row)).center())
    else:
        QTest.keyClick(d.search.field, Qt.Key.Key_Return)
    pump()


def test_search_is_lazy_cross_language_and_preserves_draft(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"interface_language": "ru"}), encoding="utf-8")
    i18n.configure(path)
    theme_manager().load(path)
    probe = Mock()
    monkeypatch.setattr("lindoma.ui.performance_settings.PerformanceSettingsPanel.check", probe)
    d = AppearanceDialog(settings_path=path)
    d.resize(520, 390)
    d.show()
    pump()
    assert d.findChild(QComboBox, "settings-jump") is None
    assert d._performance_page.content is None and d._filters_page.content is None
    QTest.keyClicks(d.search.field, "volume")
    pump()
    assert d.search.results.isVisible() and not d.active_scroll.isVisible()
    assert any(entry.card == "audio" for entry in d.search._entries)
    assert d._performance_page.content is None and d._filters_page.content is None and d._accents_page.content is None
    assert QApplication.activeModalWidget() is None
    QTest.keyClick(d.search.field, Qt.Key.Key_Escape)
    pump()
    assert d.category == "general" and d.active_scroll.isVisible() and not d.search.field.text()

    d.navigate("chat", "filters")
    d.filters.words.setPlainText("synthetic unsaved draft")
    save = Mock()
    d.filters.save.clicked.connect(save)
    d.search.field.setText("лимит символов трансляции")
    pump()
    choose(d, "live-length", mouse=True)
    assert d.category == "chat"
    focused = QApplication.focusWidget()
    assert focused is d.filters.stream_limit or d.filters.stream_limit.isAncestorOf(focused)
    assert d.filters.words.toPlainText() == "synthetic unsaved draft"
    save.assert_not_called()

    d.search.field.setText("Save filters")
    pump()
    choose(d, "save-filters")
    assert QApplication.focusWidget() is d.filters.save
    save.assert_not_called()
    d.search.field.setText("CPU threads")
    pump()
    choose(d, "cpu-threads")
    assert d.category == "performance"
    probe.assert_not_called()
    d.navigate("chat", "words")
    assert d.filters.words.toPlainText() == "synthetic unsaved draft"
    d.search.field.setText("not-a-known-setting-xxxxxxxxxxx")
    pump()
    assert d.search.no_results.isVisible()
    QTest.keyClick(d.search.field, Qt.Key.Key_Escape)
    pump()
    assert d.category == "chat" and d.active_scroll.isVisible()
    d.close()


@pytest.mark.parametrize("language,mode", [("ru", "dark"), ("en", "light")])
def test_all_actual_search_targets_and_compact_results(tmp_path, language, mode):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"interface_language": language}), encoding="utf-8")
    i18n.configure(path)
    theme_manager().load(path)
    theme_manager().apply(Appearance(mode, "blue"))
    d = AppearanceDialog(settings_path=path)
    d.resize(520, 390)
    d.show()
    pump()
    for entry in ENTRIES:
        query = entry.title_ru if language == "ru" else entry.title_en
        d.search.field.setText(query)
        pump()
        if not d._search_available(entry):
            assert entry not in d.search._entries
            continue
        assert entry in d.search._entries
        assert all(not s.isVisible() for s in d._scrolls.values())
        assert d.search.listing.horizontalScrollBar().maximum() == 0
        choose(d, entry.key)
        assert d.category == entry.category and d.active_scroll.isVisible()
        assert not d.search.field.text()
        assert d.active_scroll.horizontalScrollBar().maximum() == 0
        assert not any(s.isVisible() for s in d.active_scroll.widget().findChildren(QScrollArea))
    d.close()


def test_main_window_remains_live_while_search_results_are_visible(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"interface_language": "en"}), encoding="utf-8")
    registry = Mock(languages=[], available_sources=[])
    registry.filter_voices.return_value = []
    monkeypatch.setattr(SimpleModeController, "list_voices", lambda _: [VoiceOption("silero_ru_baya", "Baya", "silero")])
    monkeypatch.setattr(SimpleModeController, "warm_voice", lambda *args: None)
    w = MainWindow(registry, settings_path=path)
    w.show()
    w._open_settings()
    d = w._appearance_window
    d.search.field.setText("diagnostics")
    pump()
    assert d.search.results.isVisible() and QApplication.activeModalWidget() is None
    bar = w.tabs.tabBar()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
    pump()
    QTest.keyClicks(w.manual_chat.input, "independent draft")
    assert w.manual_chat.input.text() == "independent draft"
    assert d.search.field.text() == "diagnostics" and d.isVisible()
    QTest.keyClick(d.search.field, Qt.Key.Key_Escape)
    pump()
    assert d.active_scroll.isVisible() and not d.search.results.isVisible()
    assert w.manual_chat.input.text() == "independent draft"
    # Every active indexed action resolves to exactly one original control in
    # the actual bound workspace, not a placeholder or another editor.
    for category in d._keys:
        d.navigate(category)
        pump()
    for entry in ENTRIES:
        if not entry.target or not d._search_available(entry):
            continue
        name = "settings-control-" + entry.target[1:].replace(".", "-") if entry.target.startswith("@") else entry.target
        assert len(d._scrolls[entry.category].widget().findChildren(QWidget, name)) == 1, entry.key
    w.close()
