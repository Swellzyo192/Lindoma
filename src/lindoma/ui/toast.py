"""ToastNotification — WinUI-style toast notification system."""

from __future__ import annotations

from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QCloseEvent, QEnterEvent

import weakref
from enum import Enum


from lindoma.ui.i18n import tr

from PyQt6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QApplication, QSizePolicy,
)
from PyQt6.QtCore import Qt, QPropertyAnimation, QEasingCurve, QTimer, pyqtSignal

from lindoma.ui.safe_text import plain, tooltip


# ============================================
# Toast Types
# ============================================

class ToastType(Enum):
    SUCCESS = ("success", "success", "✓")
    INFO = ("info", "accent", "ℹ")
    WARNING = ("warning", "warning", "⚠")
    ERROR = ("error", "error", "✕")
    SYSTEM = ("system", "accent", "◆")


# ============================================
# Toast Widget
# ============================================

class ToastWidget(QWidget):
    """A single toast notification that slides in and fades out."""

    dismissed = pyqtSignal(object)

    def __init__(
        self,
        title: str,
        message: str,
        toast_type: ToastType = ToastType.INFO,
        duration: int = 4000,
        parent: QWidget | None=None,
    ) -> None:
        super().__init__(parent)
        self._type = toast_type
        self._duration = duration
        # Store the incoming text BEFORE _setup_ui() reads it. ``title`` goes
        # through its property setter (-> self._title); ``message`` is a plain
        # attribute read by _setup_ui. Without these the toast crashes on a real
        # QWidget (self.message was never assigned).
        self.title = title
        self.message = message
        screen = parent.screen() if parent is not None else QApplication.primaryScreen()
        max_width = screen.availableGeometry().width() - 40 if screen else 380
        self.setFixedWidth(min(380, max(1, max_width)))
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowOpacity(0.0)
        self._setup_ui()
        self._schedule_animation()

    def _setup_ui(self) -> None:
        # Main container
        container = QFrame(self)
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.addWidget(container)
        container.setProperty("role", "toast")
        container.setObjectName("toast-container")

        layout = QHBoxLayout(container)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)

        # Icon
        icon_label = QLabel(self._type.value[2])
        icon_label.setObjectName("toastIcon")
        icon_label.setProperty("role", self._type.value[1])
        icon_label.setMinimumWidth(24)
        icon_font = icon_label.font()
        icon_font.setPixelSize(18)
        icon_label.setFont(icon_font)
        layout.addWidget(icon_label)

        # Content
        content_layout = QVBoxLayout()
        content_layout.setSpacing(2)

        title_label = plain(QLabel(self.title))
        title_label.setToolTip(tooltip(self.title))
        title_font = title_label.font()
        title_font.setBold(True)
        title_label.setFont(title_font)
        content_layout.addWidget(title_label)

        msg_label = plain(QLabel(self.message))
        msg_label.setToolTip(tooltip(self.message))
        msg_label.setProperty("role", "muted")
        content_layout.addWidget(msg_label)

        for label, lines in ((title_label, 2), (msg_label, 4)):
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            # Bound long user text; the plain/escaped full text is still available.
            label.setMaximumHeight(lines * label.fontMetrics().lineSpacing() + 2)
        layout.addLayout(content_layout, 1)

        # Close button
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(32, 32)
        # Global button padding otherwise leaves 2px for the dismiss glyph.
        close_btn.setStyleSheet("padding: 0px;")
        close_btn.setAccessibleName(tr('Закрыть уведомление', 'Dismiss notification'))
        close_btn.setToolTip(tr('Закрыть уведомление', 'Dismiss notification'))
        close_btn.setProperty("role", "subtle")
        close_btn.clicked.connect(self.dismiss)
        layout.addWidget(close_btn)
        self.ensurePolished()
        self.setFixedHeight(max(72, shell.totalHeightForWidth(self.width())))

    def enterEvent(self, event: QEnterEvent | None) -> None:
        # Give readers time to inspect wrapped text and its full tooltip.
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent | None) -> None:
        if not hasattr(self, "_anim_out"):
            self._timer.start(self._duration)
        super().leaveEvent(event)

    def _schedule_animation(self) -> None:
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

    def _on_dismiss_timeout(self) -> None:
        self._fade_out()

    def _fade_out(self) -> None:
        self._anim_out = QPropertyAnimation(self, b"windowOpacity")
        self._anim_out.setDuration(250)
        self._anim_out.setStartValue(1.0)
        self._anim_out.setEndValue(0.0)
        self._anim_out.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._anim_out.finished.connect(self.close)
        self._anim_out.start()

    def closeEvent(self, event: QCloseEvent | None) -> None:
        self._timer.stop()
        self.dismissed.emit(self)
        super().closeEvent(event)

    def dismiss(self) -> None:
        self._timer.stop()
        if not hasattr(self, "_anim_out"):
            self._fade_out()

    @property
    def title(self) -> str:
        return getattr(self, "_title", "")

    @title.setter
    def title(self, value: str) -> None:
        self._title = value


# ============================================
# Toast Manager
# ============================================

class ToastManager:
    """Manages a stack of toast notifications."""

    def __init__(self) -> None:
        self._toasts: list[ToastWidget] = []
        self._y_offset = 0
        self._start_y = 20

    def show(
        self,
        title: str,
        message: str,
        toast_type: ToastType = ToastType.INFO,
        duration: int = 4000,
        parent: QWidget | None=None,
    ) -> ToastWidget:
        toast = ToastWidget(title, message, toast_type, duration, parent)
        self._toasts.append(toast)
        toast.dismissed.connect(self.on_toast_closed)
        ref = weakref.ref(toast)
        toast.destroyed.connect(lambda _obj=None: self.on_toast_closed(ref()))
        toast.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        # Position toast
        screen_obj = parent.screen() if parent is not None else QApplication.primaryScreen()
        screen = screen_obj.availableGeometry() if screen_obj else None
        if screen:
            x = screen.right() + 1 - toast.width() - 20
            y = screen.top() + self._start_y + self._y_offset
            toast.move(x, int(y))
        else:
            toast.move(20, self._start_y + self._y_offset)

        self._y_offset += toast.height() + 8
        toast.show()
        return toast

    def on_toast_closed(self, toast: ToastWidget) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
            self._restack()

    def _restack(self) -> None:
        self._y_offset = 0
        for toast in self._toasts:
            screen_obj = toast.screen()
            screen = screen_obj.availableGeometry() if screen_obj else None
            if screen:
                x = screen.right() + 1 - toast.width() - 20
                y = screen.top() + self._start_y + self._y_offset
                toast.move(x, int(y))
            else:
                toast.move(20, self._start_y + self._y_offset)
            self._y_offset += toast.height() + 8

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
    parent: QWidget | None=None,
) -> ToastWidget:
    return _manager.show(title, message, toast_type, duration, parent)


def show_success(title: str, message: str, duration: int = 4000, parent: QWidget | None=None) -> ToastWidget:
    return show_toast(title, message, ToastType.SUCCESS, duration, parent)


def show_info(title: str, message: str, duration: int = 4000, parent: QWidget | None=None) -> ToastWidget:
    return show_toast(title, message, ToastType.INFO, duration, parent)


def show_warning(title: str, message: str, duration: int = 4000, parent: QWidget | None=None) -> ToastWidget:
    return show_toast(title, message, ToastType.WARNING, duration, parent)


def show_error(title: str, message: str, duration: int = 4000, parent: QWidget | None=None) -> ToastWidget:
    return show_toast(title, message, ToastType.ERROR, duration, parent)
