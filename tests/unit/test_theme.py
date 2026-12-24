"""Stable semantic contracts rather than pinning an old theme's hex values."""

import pytest

pytest.importorskip("PyQt6.QtGui")
from PyQt6.QtGui import QPalette

from lindoma.ui.theme import WINUI_STYLESHEET
from lindoma.ui.theme import WinUIPalette as T


def luminance(color):
    rgb = [int(color.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    values = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
    return sum(c * v for c, v in zip((0.2126, 0.7152, 0.0722), values))


@pytest.mark.parametrize(
    "fg,bg",
    [
        (T.FG_PRIMARY, T.BG_PRIMARY),
        (T.FG_SECONDARY, T.BG_SECONDARY),
        (T.ACCENT_DARK, T.ACCENT),
        (T.FG_PRIMARY, T.LIST_SELECTED),
    ],
)
def test_text_contrast(fg, bg):
    hi, lo = sorted((luminance(fg), luminance(bg)), reverse=True)
    assert (hi + 0.05) / (lo + 0.05) >= 4.5


def test_palette_roles():
    p = T.apply_to_palette(QPalette())
    assert p.window().color().name() == T.BG_PRIMARY
    assert p.highlight().color().name() == T.ACCENT
    assert p.highlightedText().color().name() == T.ACCENT_DARK


@pytest.mark.parametrize(
    "selector",
    [
        "QPushButton:focus",
        "QPushButton:hover",
        "QPushButton:pressed",
        "QPushButton:disabled",
        'role="accent"',
        'role="card"',
        "QLineEdit:focus",
        "QListWidget:focus",
        "QSlider",
        "QScrollBar",
        "QTabBar",
        "Segoe UI",
    ],
)
def test_widget_states_are_styled(selector):
    assert selector in WINUI_STYLESHEET
