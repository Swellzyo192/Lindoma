"""ToastNotification — WinUI-style toast notification system."""

from __future__ import annotations

import sys
import time
from enum import Enum
from typing import Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QGraphicsOpacityEffect,
)
from PyQt6.QtCore import Qt, QPropertyAnimation, QEasingCurve, QTimer, pyqtProperty

from lindoma.ui.safe_text import plain


# ============================================
# Toast Types
# ============================================

class ToastType(Enum):
    SUCCESS = ("success", "#2ecc71", "✓")
    INFO = ("info", "#0078d4", "ℹ")
    WARNING = ("warning", "#f39c12", "⚠")
    ERROR = ("error", "#e74c3c", "✕")
    SYSTEM = ("system", "#8e44ad", "◆")


# ============================================
# Toast Widget
# ============================================

class ToastWidget(QWidget):
    """A single toast notification that slides in and fades out."""

    def __init__(
        self,
        title: str,
        message: str,
        toast_type: ToastType = ToastType.INFO,
        duration: int = 4000,
        parent=None,
    ):
        super().__init__(parent)
        self._type = toast_type
        self._duration = duration
        # Store the incoming text BEFORE _setup_ui() reads it. ``title`` goes
        # through its property setter (-> self._title); ``message`` is a plain
        # attribute read by _setup_ui. Without these the toast crashes on a real
        # QWidget (self.message was never assigned).
        self.title = title
        self.message = message
        self.setFixedWidth(380)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowOpacity(0.0)
        self._setup_ui()
        self._schedule_animation()

    def _setup_ui(self):
        # Main container
        container = QWidget(self)
        container.setFixedWidth(360)
        container.setFixedHeight(64)
        container.setStyleSheet(f"""
            QWidget#toast-container {{
                background-color: #2d2d2d;
                border: 1px solid #3a3a3a;
                border-radius: 8px;
            }}
        """)
        container.setObjectName("toast-container")

        layout = QHBoxLayout(container)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        # Icon
        icon_label = QLabel(self._type.value[2])
        icon_label.setStyleSheet(f"""
            font-size: 18px;
            color: {self._type.value[1]};
            min-width: 24px;
        """)
        layout.addWidget(icon_label)

        # Content
        content_layout = QVBoxLayout()
        content_layout.setSpacing(2)

        title_label = plain(QLabel(self._type.value[0].upper() + ": " + self.title))
        title_label.setStyleSheet("""
            font-size: 13px;
            font-weight: 600;
            color: #ffffff;
        """)
        content_layout.addWidget(title_label)

        msg_label = plain(QLabel(self.message))
        msg_label.setStyleSheet("""
            font-size: 12px;
            color: #a0a0a0;
        """)
        content_layout.addWidget(msg_label)

        layout.addLayout(content_layout)
        layout.addStretch()

        # Close button
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                border: none;
                color: #808080;
                font-size: 14px;
            }
            QPushButton:hover {
                color: #ffffff;
            }
        """)
        close_btn.clicked.connect(self.dismiss)
        layout.addWidget(close_btn)

    def _schedule_animation(self):
        # Fade in
        self._anim_in = QPropertyAnimation(self, b"windowOpacity")
        self._anim_in.setDuration(300)
        self._anim_in.setStartValue(0.0)
        self._anim_in.setEndValue(1.0)
        self._anim_in.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._anim_in.start()

        # Auto-dismiss
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_dismiss_timeout)
        self._timer.start(self._duration)

    def _on_dismiss_timeout(self):
        self._fade_out()

    def _fade_out(self):
        self._anim_out = QPropertyAnimation(self, b"windowOpacity")
        self._anim_out.setDuration(250)
        self._anim_out.setStartValue(1.0)
        self._anim_out.setEndValue(0.0)
        self._anim_out.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._anim_out.finished.connect(self.close)
        self._anim_out.start()

    def dismiss(self):
        self._timer.stop()
        self._fade_out()

    @property
    def title(self) -> str:
        return getattr(self, "_title", "")

    @title.setter
    def title(self, value: str):
        self._title = value


# ============================================
# Toast Manager
# ============================================

class ToastManager:
    """Manages a stack of toast notifications."""

    def __init__(self):
        self._toasts: list[ToastWidget] = []
        self._y_offset = 0
        self._start_y = 20

    def show(
        self,
        title: str,
        message: str,
        toast_type: ToastType = ToastType.INFO,
        duration: int = 4000,
        parent=None,
    ) -> ToastWidget:
        toast = ToastWidget(title, message, toast_type, duration, parent)
        self._toasts.append(toast)

        # Position toast
        screen = parent.screen().geometry() if parent and parent.screen() else None
        if screen:
            x = screen.right() - 400
            y = screen.top() + self._start_y + self._y_offset
            toast.move(x, int(y))
        else:
            toast.move(20, self._start_y + self._y_offset)

        self._y_offset += 76  # 64 height + 12 margin
        toast.show()
        return toast

    def on_toast_closed(self, toast: ToastWidget):
        if toast in self._toasts:
            self._toasts.remove(toast)
            self._restack()

    def _restack(self):
        self._y_offset = 0
        for toast in self._toasts:
            screen = toast.parent().screen().geometry() if toast.parent() and toast.parent().screen() else None
            if screen:
                x = screen.right() - 400
                y = screen.top() + self._start_y + self._y_offset
                toast.move(x, int(y))
            else:
                toast.move(20, self._start_y + self._y_offset)
            self._y_offset += 76

    @property
    def active_count(self) -> int:
        return len([t for t in self._toasts if t.isVisible()])


# ============================================
# Convenience Functions
# ============================================

_manager = ToastManager()


def show_toast(
    title: str,
    message: str,
    toast_type: ToastType = ToastType.INFO,
    duration: int = 4000,
    parent=None,
) -> ToastWidget:
    return _manager.show(title, message, toast_type, duration, parent)


def show_success(title: str, message: str, duration: int = 4000, parent=None):
    return show_toast(title, message, ToastType.SUCCESS, duration, parent)


def show_info(title: str, message: str, duration: int = 4000, parent=None):
    return show_toast(title, message, ToastType.INFO, duration, parent)


def show_warning(title: str, message: str, duration: int = 4000, parent=None):
    return show_toast(title, message, ToastType.WARNING, duration, parent)


def show_error(title: str, message: str, duration: int = 4000, parent=None):
    return show_toast(title, message, ToastType.ERROR, duration, parent)
