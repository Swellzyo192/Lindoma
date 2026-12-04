"""Tests for ui/theme module: WinUIPalette and WINUI_STYLESHEET."""

import pytest
Qt = pytest.importorskip("PyQt6.QtCore", reason="PyQt6 not installed")
from PyQt6.QtGui import QPalette, QColor
from voxforge.ui.theme import WinUIPalette, WINUI_STYLESHEET


class TestWinUIPaletteColors:
    def test_bg_primary(self):
        assert WinUIPalette.BG_PRIMARY == "#1c1c1c"
    def test_bg_secondary(self):
        assert WinUIPalette.BG_SECONDARY == "#2c2c2c"
    def test_bg_tertiary(self):
        assert WinUIPalette.BG_TERTIARY == "#383838"
    def test_bg_card(self):
        assert WinUIPalette.BG_CARD == "#2d2d2d"
    def test_fg_primary(self):
        assert WinUIPalette.FG_PRIMARY == "#ffffff"
    def test_fg_secondary(self):
        assert WinUIPalette.FG_SECONDARY == "#c5c5c5"
    def test_fg_tertiary(self):
        assert WinUIPalette.FG_TERTIARY == "#8a8a8a"
    def test_fg_placeholder(self):
        assert WinUIPalette.FG_PLACEHOLDER == "#a0a0a0"
    def test_accent_blue(self):
        assert WinUIPalette.ACCENT == "#0078d4"
    def test_accent_light(self):
        assert WinUIPalette.ACCENT_LIGHT == "#429feb"
    def test_accent_dark(self):
        assert WinUIPalette.ACCENT_DARK == "#005a9e"
    def test_accent_hover(self):
        assert WinUIPalette.ACCENT_HOVER == "#1a86db"
    def test_accent_pressed(self):
        assert WinUIPalette.ACCENT_PRESSED == "#006cbd"
    def test_success_color(self):
        assert WinUIPalette.SUCCESS == "#0f7b0f"
    def test_warning_color(self):
        assert WinUIPalette.WARNING == "#bf8f00"
    def test_error_color(self):
        assert WinUIPalette.ERROR == "#d13438"
    def test_border_color(self):
        assert WinUIPalette.BORDER == "#454545"
    def test_border_light(self):
        assert WinUIPalette.BORDER_LIGHT == "#5a5a5a"
    def test_list_colors(self):
        assert WinUIPalette.LIST_BG == "#202020"
        assert WinUIPalette.LIST_SELECTED == "#333333"
        assert WinUIPalette.LIST_HOVER == "#383838"
        assert WinUIPalette.LIST_ACTIVE == "#2a2a2a"


class TestApplyToPalette:
    def _make_palette(self):
        return QPalette()

    def test_apply_returns_palette(self):
        pal = self._make_palette()
        assert isinstance(WinUIPalette.apply_to_palette(pal), QPalette)

    def test_window_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.window().color().name() == "#1c1c1c"

    def test_window_text_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.windowText().color().name() == "#ffffff"

    def test_highlight_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.highlight().color().name() == "#0078d4"

    def test_highlighted_text_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.highlightedText().color().name() == "#ffffff"

    def test_button_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.button().color().name() == "#2c2c2c"

    def test_button_text_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.buttonText().color().name() == "#ffffff"

    def test_disabled_text_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        d = pal.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText)
        assert d.name() == "#8a8a8a"

    def test_tooltip_background(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.toolTipBase().color().name() == "#383838"

    def test_shadow_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.shadow().color().name() == "#000000"

    def test_base_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.base().color().name() == "#1c1c1c"

    def test_alternate_base_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.alternateBase().color().name() == "#2c2c2c"

    def test_text_color(self):
        pal = self._make_palette()
        WinUIPalette.apply_to_palette(pal)
        assert pal.text().color().name() == "#ffffff"


class TestWinUIStylesheet:
    def test_is_string(self):
        assert isinstance(WINUI_STYLESHEET, str)
    def test_not_empty(self):
        assert len(WINUI_STYLESHEET) > 100
    def test_contains_qwidget_rule(self):
        assert "QWidget" in WINUI_STYLESHEET
    def test_contains_background_color(self):
        assert "#1c1c1c" in WINUI_STYLESHEET
    def test_contains_accent_blue(self):
        assert "#0078d4" in WINUI_STYLESHEET
    def test_contains_qlineedit_styles(self):
        assert "QLineEdit" in WINUI_STYLESHEET
    def test_contains_qcombobox_styles(self):
        assert "QComboBox" in WINUI_STYLESHEET
    def test_contains_qpushbutton_styles(self):
        assert "QPushButton" in WINUI_STYLESHEET
    def test_contains_listwidget_styles(self):
        assert "QListWidget" in WINUI_STYLESHEET
    def test_contains_slider_styles(self):
        assert "QSlider" in WINUI_STYLESHEET
    def test_contains_scrollbar_styles(self):
        assert "QScrollBar" in WINUI_STYLESHEET
    def test_contains_progressbar_styles(self):
        assert "QProgressBar" in WINUI_STYLESHEET
    def test_contains_checkbox_styles(self):
        assert "QCheckBox" in WINUI_STYLESHEET
    def test_contains_tabbar_styles(self):
        assert "QTabBar" in WINUI_STYLESHEET
    def test_contains_radiobutton_styles(self):
        assert "QRadioButton" in WINUI_STYLESHEET
    def test_contains_splitter_styles(self):
        assert "QSplitter" in WINUI_STYLESHEET
    def test_contains_accent_btn_selector(self):
        assert 'objectName="accent-btn"' in WINUI_STYLESHEET
    def test_contains_primary_btn_selector(self):
        assert 'objectName="primary-btn"' in WINUI_STYLESHEET
    def test_contains_control_btn_selector(self):
        assert 'objectName="control-btn"' in WINUI_STYLESHEET
    def test_contains_statusbar_styles(self):
        assert "QStatusBar" in WINUI_STYLESHEET
    def test_contains_font_family(self):
        assert "Segoe UI" in WINUI_STYLESHEET
