"""WinUI3-style palette and application theming."""

from PyQt6.QtGui import QColor, QPalette


class WinUIPalette:
    """WinUI 3 Fluent Design color palette (dark theme).
    
    Colors sourced from Microsoft's Fluent Design System.
    https://learn.microsoft.com/en-us/windows/apps/design/style/colors/
    """
    
    # Background colors
    BG_PRIMARY = "#0x0x0x"  # Will be set below
    BG_SECONDARY = "#2c2c2c"
    BG_TERTIARY = "#383838"
    BG_CARD = "#2d2d2d"
    
    # Text colors
    FG_PRIMARY = "#ffffff"
    FG_SECONDARY = "#c5c5c5"
    FG_tertiary = "#8a8a8a"
    FG_PLACEHOLDER = "#a0a0a0"
    
    # Accent colors (WinUI default is blue)
    ACCENT = "#0078d4"
    ACCENT_LIGHT = "#429feb"
    ACCENT_DARK = "#005a9e"
    ACCENT_HOVER = "#1a86db"
    ACCENT_PRESSED = "#006cbd"
    
    # Status colors
    SUCCESS = "#0f7b0f"
    WARNING = "#bf8f00"
    ERROR = "#d13438"
    
    # Border colors
    BORDER = "#454545"
    BORDER_LIGHT = "#5a5a5a"
    
    # List colors
    LIST_BG = "#202020"
    LIST_SELECTED = "#333333"
    LIST_HOVER = "#383838"
    LIST_ACTIVE = "#2a2a2a"
    
    @classmethod
    def apply_to_palette(cls, palette: QPalette) -> QPalette:
        """Apply WinUI palette to a Qt QPalette."""
        palette.setColor(QPalette.ColorRole.Window, QColor(cls.BG_PRIMARY))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(cls.FG_PRIMARY))
        palette.setColor(QPalette.ColorRole.Base, QColor(cls.BG_PRIMARY))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor(cls.BG_SECONDARY))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(cls.BG_TERTIARY))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor(cls.FG_PRIMARY))
        palette.setColor(QPalette.ColorRole.Button, QColor(cls.BG_SECONDARY))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(cls.FG_PRIMARY))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(cls.ACCENT))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(cls.FG_PRIMARY))
        palette.setColor(QPalette.ColorRole.Text, QColor(cls.FG_PRIMARY))
        palette.setColor(QPalette.ColorRole.Light, QColor(cls.BG_TERTIARY))
        palette.setColor(QPalette.ColorRole.Midlight, QColor(cls.BG_SECONDARY))
        palette.setColor(QPalette.ColorRole.Dark, QColor(cls.BG_SECONDARY))
        palette.setColor(QPalette.ColorRole.Mid, QColor(cls.BG_SECONDARY))
        palette.setColor(QPalette.ColorRole.Shadow, QColor("#000000"))
        
        # Disabled states
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(cls.FG_tertiary))
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorGroup.Disabled, QColor(cls.FG_tertiary))
        
        return palette


# WinUI3 CSS-style stylesheet for Qt widgets
WINUI_STYLESHEET = """
/* ==========================================
   WinUI3 Fluent Design - Dark Theme
   ========================================== */

/* Base */
QWidget {
    background-color: #0x0x0x;
    color: #ffffff;
    font-family: 'Segoe UI';
    font-size: 14px;
}

QMainWindow {
    background-color: #0x0x0x;
}

QStatusBar {
    background-color: #1c1c1c;
    color: #a0a0a0;
    border-top: 1px solid #2a2a2a;
}

QStatusBar QLabel {
    color: #a0a0a0;
    font-size: 13px;
}

/* ==========================================
   Headers / Titles
   ========================================== */
QLabel[is_title="true"] {
    font-size: 20px;
    font-weight: bold;
    color: #ffffff;
}

QLabel[is_subtitle="true"] {
    font-size: 14px;
    color: #a0a0a0;
}

/* ==========================================
   Search / Input
   ========================================== */
QLineEdit {
    background-color: #2c2c2c;
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    padding: 8px 12px;
    color: #ffffff;
    selection-background-color: #0078d4;
}

QLineEdit:focus {
    border: 1px solid #0078d4;
}

QLineEdit:disabled {
    background-color: #1e1e1e;
    color: #666666;
    border: 1px solid #2a2a2a;
}

/* ==========================================
   ComboBox
   ========================================== */
QComboBox {
    background-color: #2c2c2c;
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    padding: 6px 12px;
    color: #ffffff;
    min-width: 120px;
}

QComboBox:focus {
    border: 1px solid #0078d4;
}

QComboBox::drop-down {
    border: none;
    padding-right: 8px;
}

QComboBox::down-arrow {
    image: none;
    border-left: 1px solid #3a3a3a;
    width: 20px;
}

QComboBox QAbstractItemView {
    background-color: #2c2c2c;
    border: 1px solid #3a3a3a;
    selection-background-color: #0078d4;
    selection-color: #ffffff;
    outline: none;
    padding: 4px;
}

/* ==========================================
   QListWidget / QList
   ========================================== */
QListWidget {
    background-color: #1c1c1c;
    border: 1px solid #2a2a2a;
    border-radius: 4px;
    outline: none;
    padding: 2px;
}

QListWidget:focus {
    border: 1px solid #0078d4;
}

QListWidget::item {
    padding: 6px 8px;
    border-radius: 2px;
    color: #ffffff;
}

QListWidget::item:hover {
    background-color: #2a2a2a;
}

QListWidget::item:selected {
    background-color: #0078d4;
    color: #ffffff;
}

QListWidget::item:active {
    background-color: #006cbd;
}

/* ==========================================
   Push Buttons
   ========================================== */
QPushButton {
    background-color: #2c2c2c;
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    padding: 8px 16px;
    color: #ffffff;
    font-size: 13px;
}

QPushButton:hover {
    background-color: #383838;
    border-color: #4a4a4a;
}

QPushButton:pressed {
    background-color: #0078d4;
    border-color: #0078d4;
}

QPushButton:disabled {
    background-color: #1e1e1e;
    color: #666666;
    border-color: #2a2a2a;
}

/* Control buttons (queue panel) */
QPushButton[objectName="control-btn"] {
    background-color: #2a2a2a;
    border-color: #3a3a3a;
    min-width: 100px;
}

QPushButton[objectName="control-btn"]:hover {
    background-color: #333333;
    border-color: #505050;
}

QPushButton[objectName="control-btn"]:pressed {
    background-color: #0078d4;
}

/* Accent button */
QPushButton[objectName="accent-btn"] {
    background-color: #0078d4;
    border-color: #0078d4;
    color: #ffffff;
}

QPushButton[objectName="accent-btn"]:hover {
    background-color: #1a86db;
}

QPushButton[objectName="accent-btn"]:pressed {
    background-color: #006cbd;
}

/* Primary button */
QPushButton[objectName="primary-btn"] {
    background-color: #0078d4;
    border-color: #0078d4;
    font-weight: bold;
}

QPushButton[objectName="primary-btn"]:hover {
    background-color: #1a86db;
}

QPushButton[objectName="primary-btn"]:pressed {
    background-color: #006cbd;
}

/* ==========================================
   Slider
   ========================================== */
QSlider::groove:horizontal {
    height: 4px;
    background: #3a3a3a;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #0078d4;
    border: 2px solid #006cbd;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}

QSlider::handle:horizontal:hover {
    background: #1a86db;
}

QSlider::handle:horizontal:pressed {
    background: #006cbd;
}

QSlider::sub-page:horizontal {
    background: #0078d4;
    border-radius: 2px;
}

/* ==========================================
   Splitter
   ========================================== */
QSplitter::handle {
    background-color: #2a2a2a;
}

QSplitter::handle:horizontal {
    width: 4px;
}

QSplitter::handle:hover {
    background-color: #0078d4;
}

/* ==========================================
   Scrollbars (WinUI style)
   ========================================== */
QScrollBar:vertical {
    background: #1c1c1c;
    width: 12px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #3a3a3a;
    border-radius: 6px;
    min-height: 30px;
}

QScrollBar::handle:vertical:hover {
    background: #4a4a4a;
}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical {
    background: none;
}

QScrollBar:horizontal {
    background: #1c1c1c;
    height: 12px;
    margin: 0;
}

QScrollBar::handle:horizontal {
    background: #3a3a3a;
    border-radius: 6px;
    min-width: 30px;
}

QScrollBar::handle:horizontal:hover {
    background: #4a4a4a;
}

/* ==========================================
   Tooltips
   ========================================== */
QToolTip {
    background-color: #2c2c2c;
    color: #ffffff;
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    padding: 6px 10px;
}

/* ==========================================
   Progress indicators
   ========================================== */
QProgressBar {
    background: #2c2c2c;
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    text-align: center;
}

QProgressBar::chunk {
    background: #0078d4;
    border-radius: 3px;
}
"""
