"""Adaptive two-state Settings navigation and real rendered geometry."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QScrollArea

from lindoma.ui import i18n
from lindoma.ui.appearance import AppearanceDialog
from lindoma.ui.theme import ACCENTS, MODES, theme_manager


KEYS = ("general", "chat", "voice", "performance", "diagnostics")
TITLES = {
    "ru": ("Общие", "Чат", "Голос и звук", "Производительность", "Диагностика"),
    "en": ("General", "Chat", "Voice and sound", "Performance", "Diagnostics"),
}


def pump():
    app = QApplication.instance()
    app.processEvents()
    QTest.qWait(1)
    app.processEvents()


def dialog(path: Path, language: str, mode: str="dark", accent: str="mint"):
    path.write_text(json.dumps({"interface_language": language,
                                "appearance": {"mode": mode, "accent": accent}}),
                    encoding="utf-8")
    assert i18n.configure(path) == language
    theme_manager().load(path)
    d = AppearanceDialog(settings_path=path)
    d.show()
    pump()
    return d


def assert_controls(d, language):
    assert d._nav_mode in {"compact", "expanded"}
    assert d._keys == KEYS and d._titles == TITLES[language]
    assert len(d.nav_buttons) == 5
    assert not d.nav_toggle.icon().isNull()
    assert d.nav_toggle.accessibleName() and d.nav_toggle.toolTip()
    compact, expanded, maximum, total = d._navigation_bounds()
    width, content = d.navigation_splitter.sizes()
    assert compact <= width <= maximum <= 320
    assert width + content <= total + 2
    for b, title in zip(d.nav_buttons, TITLES[language], strict=True):
        assert not b.icon().isNull() and not b.icon().pixmap(22, 22).isNull()
        assert b.accessibleName() == b.toolTip() == title
        assert b.isVisible()
        if d._nav_mode == "compact":
            assert b.text() == ""
        else:
            assert b.text() == title
            assert width >= expanded
            assert QFontMetrics(b.font()).horizontalAdvance(title) + b.iconSize().width() < b.width()
    assert [i for i, button in enumerate(d.nav_buttons) if button.isChecked()] == [KEYS.index(d.category)]


def assert_category_geometry(d, category, language):
    QTest.mouseClick(d.nav_buttons[KEYS.index(category)], Qt.MouseButton.LeftButton)
    pump()
    assert d.category == category
    assert_controls(d, language)
    scroll = d.active_scroll
    assert scroll.isVisible()
    horizontal = scroll.horizontalScrollBar()
    assert horizontal.maximum() == 0, (
        language, category, d.width(), d._nav_mode, d.navigation_splitter.sizes(),
        scroll.viewport().width(), scroll.widget().minimumSizeHint().width())
    assert not [child.objectName() for child in scroll.findChildren(QScrollArea) if child.isVisible()]


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("mode", list(MODES))
@pytest.mark.parametrize("accent", list(ACCENTS))
def test_all_themes_widths_and_categories(tmp_path, language, mode, accent):
    d = dialog(tmp_path / "settings.json", language, mode, accent)
    for width in (520, 640, 800, 1024):
        d.resize(width, 640)
        pump()
        for key in KEYS:
            assert_category_geometry(d, key, language)
    d.close()


def _drag_to(d, width):
    splitter = d.navigation_splitter
    handle = splitter.handle(1)
    center = handle.rect().center()
    delta = width - splitter.sizes()[0]
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    QTest.mouseMove(handle, center + QPoint(delta, 0), delay=5)
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                       handle.rect().center(), delay=5)
    pump()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_real_drag_snap_clamp_manual_toggle_persistence_and_draft(tmp_path, language):
    path = tmp_path / "settings.json"
    d = dialog(path, language)
    d.resize(1100, 690)
    d.navigate("voice")
    d.accents.words.setPlainText("кот=к+от")
    pump()
    assert d._nav_mode == "expanded"
    QTest.mouseClick(d.nav_toggle, Qt.MouseButton.LeftButton)
    pump()
    assert d._nav_mode == "compact"
    compact, expanded, maximum, _ = d._navigation_bounds()
    assert maximum > expanded
    target = min(maximum, expanded + 15)
    _drag_to(d, target)
    assert d._nav_mode == "expanded"
    assert d.navigation_splitter.sizes()[0] >= expanded
    _drag_to(d, maximum + 100)
    assert d.navigation_splitter.sizes()[0] <= maximum <= 320
    assert d._nav_mode == "expanded"
    previous_width = d.navigation_splitter.sizes()[0]
    _drag_to(d, compact + 8)
    assert d._nav_mode == "compact"
    assert d.navigation_splitter.sizes()[0] == compact
    QTest.qWait(280)
    config = json.loads(path.read_text(encoding="utf-8"))["settings_sidebar"]
    assert config["collapsed"] is True and config["width"] >= expanded
    d.resize(520, 620)
    pump()
    assert d.category == "voice" and d.accents.words.toPlainText() == "кот=к+от"
    d.resize(1100, 690)
    pump()
    assert d._nav_mode == "compact"
    assert d.category == "voice"
    QTest.mouseClick(d.nav_toggle, Qt.MouseButton.LeftButton)
    pump()
    assert d._nav_mode == "expanded"
    assert d.navigation_splitter.sizes()[0] >= previous_width - 2
    assert d.accents.words.toPlainText() == "кот=к+от"
    d.resize(520, 620)
    pump()
    assert d._nav_mode == "compact"
    assert d.category == "voice"
    d.resize(1100, 690)
    pump()
    assert d._nav_mode == "expanded"
    assert d.accents.words.toPlainText() == "кот=к+от"
    d.close()
    d = AppearanceDialog(settings_path=path)
    d.resize(1100, 690)
    d.show()
    pump()
    assert d._nav_mode == "expanded"
    assert d.navigation_splitter.sizes()[0] == json.loads(path.read_text())["settings_sidebar"]["width"]
    d.close()


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("px", [13, 16, 20])
def test_font_metrics_threshold_and_rendered_geometry(tmp_path, language, px):
    d = dialog(tmp_path / "settings.json", language)
    app = QApplication.instance()
    original = app.styleSheet()
    try:
        app.setStyleSheet(original + f"\nQWidget {{ font-size: {px}px; }}")
        pump()
        for width in (520, 640, 800, 1024):
            d.resize(width, 690)
            pump()
            for category in KEYS:
                assert_category_geometry(d, category, language)
    finally:
        d.close()
        app.setStyleSheet(original)


def test_language_choice_is_saved_and_applied_on_relaunch(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    d = dialog(path, "ru")
    for selected, expected in (("en", "en"), ("ru", "ru"), ("system", "en")):
        if selected == "system":
            monkeypatch.setattr(i18n, "system_language", lambda: "en")
        d.language_combo.setCurrentIndex(d.language_combo.findData(selected))
        pump()
        assert json.loads(path.read_text(encoding="utf-8"))["interface_language"] == selected
        d.close()
        assert i18n.configure(path) == expected
        d = AppearanceDialog(settings_path=path)
        d.show()
        pump()
        assert d._titles == TITLES[expected]
        assert d.language_combo.currentData() == selected
        assert_controls(d, expected)
    d.close()
