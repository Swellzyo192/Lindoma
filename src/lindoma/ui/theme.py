"""Fluent-inspired dark design tokens. This is Qt Widgets, not native WinUI."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import cast

from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

from lindoma.core.settings_store import read_settings, update_settings


class WinUIPalette:
    BG_PRIMARY = "#191b20"
    BG_SECONDARY = "#23262d"
    BG_TERTIARY = "#30343d"
    BG_CARD = BG_SECONDARY
    FG_PRIMARY = "#f5f6f8"
    FG_SECONDARY = "#bcc3ce"
    FG_TERTIARY = "#979eaa"
    FG_PLACEHOLDER = FG_TERTIARY
    ACCENT = "#82e3bd"
    ACCENT_LIGHT = "#a1efd2"
    ACCENT_DARK = "#10271f"
    ACCENT_HOVER = "#96eac9"
    ACCENT_PRESSED = "#69caa5"
    SUCCESS = ACCENT
    WARNING = "#f2cb78"
    ERROR = "#ffaaaa"
    BORDER = "#434954"
    BORDER_LIGHT = "#727d89"
    LIST_BG = "#1e2127"
    LIST_SELECTED = "#29463c"
    LIST_HOVER = "#363c46"
    LIST_ACTIVE = LIST_SELECTED

    @classmethod
    def apply_to_palette(cls, palette):
        roles = {
            "Window": cls.BG_PRIMARY,
            "WindowText": cls.FG_PRIMARY,
            "Base": cls.LIST_BG,
            "AlternateBase": cls.BG_SECONDARY,
            "ToolTipBase": cls.BG_TERTIARY,
            "ToolTipText": cls.FG_PRIMARY,
            "Button": cls.BG_TERTIARY,
            "ButtonText": cls.FG_PRIMARY,
            "Highlight": cls.ACCENT,
            "HighlightedText": cls.ACCENT_DARK,
            "Text": cls.FG_PRIMARY,
            "PlaceholderText": cls.FG_PLACEHOLDER,
            "Light": cls.BORDER_LIGHT,
            "Midlight": cls.BORDER,
            "Dark": cls.BG_PRIMARY,
            "Mid": cls.BG_SECONDARY,
            "Shadow": "#000000",
            "Link": cls.ACCENT,
            "LinkVisited": cls.ACCENT_LIGHT,
        }
        for role, value in roles.items():
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
        for role in ("WindowText", "Text", "ButtonText"):
            palette.setColor(
                QPalette.ColorGroup.Disabled,
                getattr(QPalette.ColorRole, role),
                QColor(cls.FG_TERTIARY),
            )
        return palette

    # Tokens shared by the default stylesheet and runtime palette variants.
    BUTTON_BORDER = "#515a67"
    BUTTON_HOVER = "#3a404b"
    BUTTON_PRESSED = "#282d35"
    DISABLED_BG = "#292c31"
    DISABLED_BORDER = "#383d46"
    POPUP = "#2c3038"
    PROGRESS = "#396e5b"
    CHECKMARK = (Path(__file__).resolve().parents[1] / "assets" / "check-dark.png").as_posix()


_QSS = """
QWidget { color: @FG_PRIMARY@; font-family: "Segoe UI Variable", "Segoe UI", "Noto Sans", sans-serif; font-size: 13px; }
QMainWindow, QDialog, QWidget#centralwidget { background: @BG_PRIMARY@; }
QLabel { background: transparent; }
QFrame[role="card"] { background: @BG_SECONDARY@; border: 1px solid @BORDER@; border-radius: 8px; }
QLabel[role="title"], QLabel[is_title="true"] { font-size: 24px; font-weight: 600; }
QLabel[role="heading"] { font-size: 17px; font-weight: 600; }
QLabel[role="subtitle"], QLabel[role="muted"], QLabel[is_subtitle="true"] { color: @FG_SECONDARY@; }
QLabel[is_accent="true"] { color: @ACCENT@; }
QLabel[is_success="true"] { color: @SUCCESS@; }
QLabel[is_warning="true"] { color: @WARNING@; }
QLabel[is_error="true"] { color: @ERROR@; }

QPushButton, QToolButton {
    background: @BG_TERTIARY@; color: @FG_PRIMARY@; border: 1px solid @BUTTON_BORDER@; border-radius: 5px;
    padding: 5px 12px; min-height: 18px;
}
QPushButton:hover, QToolButton:hover { background: @BUTTON_HOVER@; }
QPushButton:pressed, QToolButton:pressed { background: @BUTTON_PRESSED@; }
QPushButton:checked, QToolButton:checked { background: @LIST_SELECTED@; border-color: @ACCENT@; }
QPushButton[role="subtle"] { background: transparent; border-color: transparent; }
QPushButton[role="subtle"]:hover { background: @LIST_HOVER@; }
QPushButton[role="accent"], QPushButton#accent-btn, QPushButton#primary-btn {
    background: @ACCENT@; color: @ACCENT_DARK@; border-color: @ACCENT@; font-weight: 600;
}
QPushButton[role="accent"]:hover, QPushButton#accent-btn:hover, QPushButton#primary-btn:hover { background: @ACCENT_HOVER@; }
QPushButton[role="accent"]:pressed, QPushButton#accent-btn:pressed, QPushButton#primary-btn:pressed { background: @ACCENT_PRESSED@; }
QPushButton:focus, QToolButton:focus, QPushButton[role="accent"]:focus, QPushButton[role="subtle"]:focus,
QPushButton#accent-btn:focus, QPushButton#primary-btn:focus { border: 2px solid @FG_PRIMARY@; padding: 4px 11px; }
QPushButton:disabled, QToolButton:disabled, QPushButton[role="accent"]:disabled, QPushButton#accent-btn:disabled,
QPushButton#primary-btn:disabled { background: @DISABLED_BG@; color: @FG_TERTIARY@; border-color: @DISABLED_BORDER@; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background: @BG_TERTIARY@; color: @FG_PRIMARY@; border: 1px solid @BUTTON_BORDER@;
    border-bottom-color: @BORDER_LIGHT@; border-radius: 4px; padding: 5px;
    selection-background-color: @ACCENT@; selection-color: @ACCENT_DARK@;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus,
QPlainTextEdit:focus { border-bottom: 2px solid @ACCENT@; }
QComboBox { combobox-popup: 0; }
QComboBox QAbstractItemView, QMenu, QToolTip {
    background: @POPUP@; color: @FG_PRIMARY@; border: 1px solid @BUTTON_BORDER@;
    selection-background-color: @LIST_SELECTED@; selection-color: @FG_PRIMARY@; padding: 4px;
}
QMenu::item { padding: 6px 16px; }
QMenu::item:selected { background: @LIST_SELECTED@; }
QListWidget, QTreeView, QTableView { background: @LIST_BG@; color: @FG_PRIMARY@; border: 1px solid @BORDER@; border-radius: 5px; }
QListWidget:focus, QTreeView:focus, QTableView:focus { border-color: @ACCENT@; }
QListWidget::item:selected, QTreeView::item:selected, QTableView::item:selected { background: @LIST_SELECTED@; color: @FG_PRIMARY@; }
QListWidget::item:hover:!selected { background: @LIST_HOVER@; }
QScrollArea { background: @BG_PRIMARY@; border: 0; }
QWidget[role="surface"] { background: @BG_PRIMARY@; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid @BORDER_LIGHT@; border-radius: 3px; background: @BG_SECONDARY@; }
QCheckBox::indicator:checked { background: @ACCENT@; border-color: @ACCENT@; image: url("@CHECKMARK@"); }
QCheckBox { border: 2px solid transparent; border-radius: 3px; }
QCheckBox:focus { border-color: @FG_PRIMARY@; }
QScrollBar:vertical { width: 10px; background: transparent; }
QScrollBar:horizontal { height: 10px; background: transparent; }
QScrollBar::handle { background: @BORDER_LIGHT@; border-radius: 4px; min-height: 20px; min-width: 20px; }
QScrollBar::handle:hover { background: @FG_SECONDARY@; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QSplitter::handle { background: @BORDER@; }
QSplitter::handle:hover { background: @ACCENT@; }
QSlider::groove:horizontal { height: 4px; background: @BUTTON_BORDER@; border-radius: 2px; }
QSlider::sub-page:horizontal { background: @ACCENT@; border-radius: 2px; }
QSlider::handle:horizontal { background: @ACCENT@; border: 2px solid @BG_SECONDARY@; width: 14px; margin: -6px 0; border-radius: 9px; }
QSlider::handle:horizontal:focus { border-color: @FG_PRIMARY@; }
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled { background: @BORDER_LIGHT@; }
QProgressBar { background: @BG_TERTIARY@; color: @FG_PRIMARY@; border-radius: 3px; text-align: center; }
QProgressBar::chunk { background: @PROGRESS@; border-radius: 3px; }
QCheckBox, QRadioButton { spacing: 6px; }
QTabWidget::pane { border: none; padding-top: 10px; }
QTabBar { qproperty-drawBase: 0; }
/* The scroll arrows are 16 px wide: with the padding of a button no room is left for them. */
QTabBar QToolButton, QTabBar QToolButton:focus { padding: 0px; }
QTabBar::tab { background: @BG_SECONDARY@; color: @FG_SECONDARY@; padding: 6px 12px; }
QTabBar::tab:selected { color: @FG_PRIMARY@; border-bottom: 2px solid @ACCENT@; }
QStatusBar { background: @BG_PRIMARY@; color: @FG_SECONDARY@; border-top: 1px solid @BORDER@; }
QStatusBar::item { border: none; }
QGroupBox { border: 1px solid @BORDER@; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QWidget#voice-picker-row[voiceSelected="true"] { background: @LIST_SELECTED@; border-left: 3px solid @ACCENT@; }
QLabel[role="voiceChip"] { background: @BG_TERTIARY@; color: @FG_PRIMARY@; border: 1px solid @BORDER@; border-radius: 4px; padding: 2px 6px; font-size: 11px; }
QLabel[role="voiceAvatar"] { background: @BG_TERTIARY@; color: @FG_PRIMARY@; border-radius: 18px; font-weight: 600; }
QLabel#select-icon { color: @FG_SECONDARY@; font-size: 16px; }
QWidget#voice-picker-row[voiceSelected="true"] QLabel#select-icon { color: @ACCENT@; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; }
QLabel[role="accent"] { color: @ACCENT@; }
QLabel[role="success"] { color: @SUCCESS@; }
QLabel[role="warning"] { color: @WARNING@; }
QLabel[role="error"] { color: @ERROR@; }
QFrame[role="toast"] { background: @BG_SECONDARY@; border: 1px solid @BORDER_LIGHT@; border-radius: 8px; }
QWidget#queueCard[active="true"] { background: @LIST_SELECTED@; border: 1px solid @ACCENT@; border-radius: 5px; }
"""


@dataclass(frozen=True)
class Appearance:
    mode: str = "dark"
    accent: str = "mint"


# Names in Russian and English.
MODES = {"dark": ("Ночная", "Dark"), "light": ("Дневная", "Light")}
ACCENTS = {
    "mint": ("Мята", "Mint"),
    "blue": ("Лазурь", "Azure"),
    "violet": ("Фиолетовый", "Violet"),
    "amber": ("Янтарь", "Amber"),
    "rose": ("Роза", "Rose"),
}
# First color is the saturated daytime tone; second is its brighter nighttime counterpart.
_ACCENT_VALUES = {
    "mint": ("#00694a", "#82e3bd"),
    "blue": ("#005da5", "#83caff"),
    "violet": ("#6842a1", "#c5acff"),
    "amber": ("#825400", "#ffd083"),
    "rose": ("#9f3658", "#ffaac6"),
}


def normalize(mode: object = None, accent: object = None) -> Appearance:
    return Appearance(
        mode if isinstance(mode, str) and mode in MODES else "dark",
        accent if isinstance(accent, str) and accent in ACCENTS else "mint",
    )


def _blend(a, b, weight):
    rgb = lambda color: tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(
        f"{round(x * (1 - weight) + y * weight):02x}" for x, y in zip(rgb(a), rgb(b))
    )


@lru_cache(maxsize=10)
def palette_for(appearance: Appearance) -> type[WinUIPalette]:
    day = appearance.mode == "light"
    accent = _ACCENT_VALUES[appearance.accent][0 if day else 1]
    values = {}
    if day:
        values.update(
            CHECKMARK=(
                Path(__file__).resolve().parents[1] / "assets" / "check-light.png"
            ).as_posix(),
            BG_PRIMARY="#f5f6f8",
            BG_SECONDARY="#ffffff",
            BG_TERTIARY="#f2f3f5",
            FG_PRIMARY="#192129",
            FG_SECONDARY="#45505c",
            FG_TERTIARY="#596572",
            BORDER="#c5cad1",
            BORDER_LIGHT="#74808d",
            LIST_BG="#ffffff",
            LIST_HOVER="#e8ecf1",
            BUTTON_BORDER="#aeb6bf",
            BUTTON_HOVER="#e3e8ed",
            BUTTON_PRESSED="#d9dfe5",
            DISABLED_BG="#eaedf0",
            DISABLED_BORDER="#cbd2d9",
            POPUP="#ffffff",
            WARNING="#805000",
            ERROR="#aa2639",
            SUCCESS="#00694a",
        )
    if day or appearance.accent != "mint":
        values.update(
            ACCENT=accent,
            ACCENT_DARK="#ffffff" if day else "#172028",
            ACCENT_LIGHT=_blend(accent, "#000000" if day else "#ffffff", 0.12),
            ACCENT_HOVER=_blend(accent, "#000000" if day else "#ffffff", 0.12),
            ACCENT_PRESSED=_blend(accent, "#000000", 0.18),
            LIST_SELECTED=_blend("#ffffff" if day else "#20252b", accent, 0.18),
            PROGRESS=_blend("#ffffff" if day else "#10141a", accent, 0.34),
        )
    values["BG_CARD"] = values.get("BG_SECONDARY", WinUIPalette.BG_CARD)
    values["FG_PLACEHOLDER"] = values.get("FG_TERTIARY", WinUIPalette.FG_TERTIARY)
    values["LIST_ACTIVE"] = values.get("LIST_SELECTED", WinUIPalette.LIST_SELECTED)
    return type("FluentPalette", (WinUIPalette,), values)


def stylesheet_for(tokens: type[WinUIPalette]) -> str:
    import re

    return re.sub(r"@(\w+)@", lambda match: getattr(tokens, match[1]), _QSS)


WINUI_STYLESHEET = stylesheet_for(WinUIPalette)


class ThemeManager(QObject):
    changed = pyqtSignal()

    def __init__(self, app: QCoreApplication | None) -> None:
        super().__init__(app)
        self.active = Appearance()
        self.path: Path | None = None

    def load(self, path: Path | None) -> None:
        self.path = path
        value = read_settings(path).get("appearance") if path is not None else None
        saved = cast("dict[str, object]", value) if isinstance(value, dict) else {}
        self.apply(normalize(saved.get("mode"), saved.get("accent")))

    def apply(self, choice: Appearance) -> None:
        self.active = normalize(choice.mode, choice.accent)
        tokens = palette_for(self.active)
        app = QApplication.instance()
        app.setPalette(tokens.apply_to_palette(QPalette()))
        app.setStyleSheet(stylesheet_for(tokens))
        self.changed.emit()

    def save(self, choice: Appearance) -> None:
        choice = normalize(choice.mode, choice.accent)
        if self.path is not None:

            def write(data):
                appearance = data.get("appearance")
                if not isinstance(appearance, dict):
                    appearance = data["appearance"] = {}
                appearance.update(mode=choice.mode, accent=choice.accent)

            update_settings(self.path, write)
        self.apply(choice)


def theme_manager() -> ThemeManager:
    app = QApplication.instance()
    if not hasattr(app, "_lindoma_theme"):
        app._lindoma_theme = ThemeManager(app)
    return app._lindoma_theme


def current_palette():
    app = QApplication.instance()
    if app is None or not hasattr(app, "_lindoma_theme"):
        return WinUIPalette
    return palette_for(app._lindoma_theme.active)
