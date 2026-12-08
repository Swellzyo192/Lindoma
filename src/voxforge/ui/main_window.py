"""MainWindow — primary app window with all panels and animations."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QMainWindow, QVBoxLayout, QWidget, QHBoxLayout,
    QLabel, QStatusBar, QSplitter,
)
from PyQt6.QtCore import Qt, QPoint, QPropertyAnimation, QEasingCurve, QTimer, QSequentialAnimationGroup, QParallelAnimationGroup
from PyQt6.QtGui import QLinearGradient, QPalette, QColor


from voxforge.ui.voice_picker import VoicePicker
from voxforge.ui.queue_panel import QueuePanel
from voxforge.ui.theme import WinUIPalette, WINUI_STYLESHEET


# ============================================
# Animation helpers
# ============================================

def _fade_in(widget: QWidget, duration: int = 400):
    """Fade in a widget from opacity 0 to 1."""
    try:
        anim = QPropertyAnimation(widget, b"windowOpacity")
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        anim.start()
    except RuntimeError:
        pass  # widget already deleted — the timer fired after teardown


def _slide_up(widget: QWidget, start_offset: int = 30, duration: int = 500):
    """Slide a widget up into view."""
    try:
        widget.move(widget.x(), widget.y() + start_offset)
    except RuntimeError:
        return  # widget already deleted — the timer fired after teardown
    anim = QPropertyAnimation(widget, b"pos")
    anim.setDuration(duration)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.setStartValue(widget.pos())
    anim.setEndValue(QPoint(widget.x(), widget.y() - start_offset))
    anim.start()


def _scale_in(widget: QWidget, duration: int = 300):
    """Subtle scale-in effect (uses windowOpacity as proxy)."""
    anim = QPropertyAnimation(widget, b"windowOpacity")
    anim.setDuration(duration)
    anim.setStartValue(0.85)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutElastic)
    anim.start()


# ============================================
# MainWindow
# ============================================

class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self, registry):
        super().__init__()
        self._registry = registry
        self.setWindowTitle("VoxForge — Multi-Engine Chat TTS")
        self.resize(960, 720)
        self.setWindowOpacity(0.0)
        self._apply_winui_style()
        self._setup_ui()

    def _apply_winui_style(self):
        """Apply WinUI3 Fluent Design dark theme."""
        palette = self.palette()
        WinUIPalette.apply_to_palette(palette)
        self.setPalette(palette)
        self.setStyleSheet(WINUI_STYLESHEET)
        # Subtle gradient background on the central widget
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def _setup_ui(self):
        # Central widget
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 12, 16, 8)
        layout.setSpacing(8)

        # Header bar
        header = QHBoxLayout()
        header.setSpacing(12)
        
        title = QLabel("VoxForge")
        title.setStyleSheet("""
            font-size: 22px;
            font-weight: 300;
            color: #ffffff;
            padding: 4px 0;
        """)
        header.addWidget(title)
        
        header.addStretch()
        
        self.status_label = QLabel("Готов к работе")
        self.status_label.setStyleSheet("""
            color: #a0a0a0;
            font-size: 13px;
            padding: 4px 12px;
            background-color: #2a2a2a;
            border-radius: 4px;
        """)
        header.addWidget(self.status_label)
        layout.addLayout(header)

        # Main splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("main-splitter")
        splitter.setHandleWidth(3)
        
        # Left panel
        left = QWidget()
        left.setObjectName("left-panel")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)
        
        left_title = QLabel("🎙 Библиотека голосов")
        left_title.setStyleSheet("""
            font-size: 15px;
            font-weight: 600;
            color: #ffffff;
            padding: 8px 0 4px 0;
        """)
        left_layout.addWidget(left_title)
        
        self.voice_picker = VoicePicker(self._registry)
        left_layout.addWidget(self.voice_picker, 1)
        splitter.addWidget(left)

        # Right panel
        right = QWidget()
        right.setObjectName("right-panel")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)
        
        right_title = QLabel("📋 Очередь озвучки")
        right_title.setStyleSheet("""
            font-size: 15px;
            font-weight: 600;
            color: #ffffff;
            padding: 8px 0 4px 0;
        """)
        right_layout.addWidget(right_title)
        
        self.queue_panel = QueuePanel(self._registry)
        right_layout.addWidget(self.queue_panel, 1)
        splitter.addWidget(right)

        splitter.setSizes([420, 540])
        layout.addWidget(splitter)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.setStyleSheet("""
            QStatusBar {
                background-color: #1c1c1c;
                color: #808080;
                font-size: 12px;
                border-top: 1px solid #2a2a2a;
                padding: 2px 8px;
            }
            QStatusBar QLabel {
                color: #808080;
                font-size: 12px;
                padding: 0 8px;
            }
        """)
        # Status dots: green (ready), yellow (warning), red (error), blue (active)
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet("color: #2ecc71; font-size: 10px;")
        self.status_bar.addPermanentWidget(self._status_dot)
        self.status_bar.showMessage("Подключите чат → выберите голос → Старт")

        # Startup animation: fade + slide
        QTimer.singleShot(100, lambda: _fade_in(self, 400))
        QTimer.singleShot(200, lambda: _slide_up(central, 30, 500))

    def add_chat_message(self, message):
        """Add a message from chat to the queue."""
        self.queue_panel.add_message(message)
        self.status_label.setText(f"Новое сообщение от {message.user}")

    def set_status(self, message: str, color: str = ""):
        """Update status text and dot color."""
        self.status_label.setText(message)
        if color:
            self.status_label.setStyleSheet(f"color: {color};")
            self._status_dot.setStyleSheet(f"color: {color}; font-size: 10px;")
        else:
            self.status_label.setStyleSheet("")
            # Reset dot color based on message
            if "Ошибка" in message or "ошибка" in message:
                self._status_dot.setStyleSheet("color: #d13438; font-size: 10px;")
            elif "Пауза" in message or "Очередь пуста" in message:
                self._status_dot.setStyleSheet("color: #bf8f00; font-size: 10px;")
            elif "Играет" in message:
                self._status_dot.setStyleSheet("color: #2ecc71; font-size: 10px;")
            else:
                self._status_dot.setStyleSheet("color: #2ecc71; font-size: 10px;")
