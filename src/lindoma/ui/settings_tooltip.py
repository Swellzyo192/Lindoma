"""Delayed, noninteractive labels for the compact Settings sidebar."""

from collections.abc import Sequence
from typing_extensions import override

from PyQt6.QtCore import QEvent, QObject, QPoint, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QAbstractButton, QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from lindoma.ui.theme import current_palette


class SidebarTooltip(QObject):
    DELAY_MS = 400
    FADE_MS = 120

    def __init__(self, parent: QWidget, buttons: Sequence[QAbstractButton]) -> None:
        super().__init__(parent)
        self._window = parent
        self._buttons = tuple(buttons)
        self._compact = False
        self._target: QAbstractButton | None = None
        self._suppressed: QAbstractButton | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.DELAY_MS)
        self._timer.timeout.connect(self._show)

        self._popup = QFrame(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                             | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput)
        self._popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._popup.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._popup.setWindowModality(Qt.WindowModality.NonModal)
        layout = QVBoxLayout(self._popup)
        layout.setContentsMargins(10, 7, 10, 7)
        self._label = QLabel()
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setWordWrap(True)
        layout.addWidget(self._label)
        self._fade = QPropertyAnimation(self._popup, b"windowOpacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._animated = False
        parent.installEventFilter(self)
        for button in self._buttons:
            button.installEventFilter(self)

    def set_compact(self, compact: bool) -> None:
        if compact != self._compact:
            self.cancel()
            self._compact = compact

    @staticmethod
    def _pointer_inside(button: QAbstractButton) -> bool:
        return button.rect().contains(button.mapFromGlobal(QCursor.pos()))

    def cancel(self, *, suppress_current: bool = True) -> None:
        if suppress_current and self._target is not None and self._pointer_inside(self._target):
            self._suppressed = self._target
        self._timer.stop()
        self._target = None
        self._fade.stop()
        self._popup.hide()
        if self._animated:
            self._popup.setWindowOpacity(1.0)
            self._animated = False

    @override
    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if event is None:
            return False
        kind = event.type()
        if watched is self._window:
            if kind in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Hide, QEvent.Type.Close,
                        QEvent.Type.WindowDeactivate, QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
                self.cancel()
        elif isinstance(watched, QAbstractButton) and watched in self._buttons:
            if kind == QEvent.Type.ToolTip:
                # Keep the full tooltip/accessibility strings, but do not show
                # the native tooltip alongside this compact-navigation label.
                return True
            if kind == QEvent.Type.Enter and self._compact:
                if watched is self._suppressed:
                    return False
                self._suppressed = None
                self.cancel(suppress_current=False)
                self._target = watched
                self._timer.start()
            elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
                self._suppressed = watched
                self.cancel()
            elif kind == QEvent.Type.Leave:
                if watched is self._suppressed and not self._pointer_inside(watched):
                    self._suppressed = None
                if watched is self._target:
                    self.cancel(suppress_current=False)
            elif watched is self._target and kind in (
                QEvent.Type.Hide, QEvent.Type.EnabledChange, QEvent.Type.Move, QEvent.Type.Resize,
            ):
                self.cancel()
        return False

    def _show(self) -> None:
        button = self._target
        if (not self._compact or button is None or not button.isVisible()
                or not button.isEnabled() or not button.underMouse()):
            self.cancel()
            return
        text = button.toolTip() or button.accessibleName()
        if not text:
            self.cancel()
            return
        palette = current_palette()
        self._popup.setStyleSheet(
            f'QFrame {{ background: {palette.BG_TERTIARY}; '
            f'border: 1px solid {palette.BORDER_LIGHT}; border-radius: 6px; }} '
            f'QFrame QLabel {{ color: {palette.FG_PRIMARY}; background: transparent; }}')
        screen = QApplication.screenAt(button.mapToGlobal(button.rect().center())) or button.screen()
        if screen is None:
            self.cancel()
            return
        bounds = screen.availableGeometry()
        self._label.setMaximumWidth(max(32, min(320, bounds.width() - 24)))
        self._label.setText(text)
        self._popup.adjustSize()

        origin = button.mapToGlobal(QPoint(0, 0))
        width, height = self._popup.width(), self._popup.height()
        x = origin.x() + button.width() + 8
        if x + width > bounds.right() + 1:
            x = origin.x() - width - 8
        y = origin.y() + (button.height() - height) // 2
        x = max(bounds.left(), min(x, bounds.right() - width + 1))
        y = max(bounds.top(), min(y, bounds.bottom() - height + 1))
        self._popup.move(x, y)

        fade = (
            QApplication.platformName() not in ("offscreen", "minimal")
            and QApplication.isEffectEnabled(Qt.UIEffect.UI_General)
            and QApplication.isEffectEnabled(Qt.UIEffect.UI_FadeTooltip)
        )
        self._animated = fade
        if fade:
            self._popup.setWindowOpacity(0.0)
        self._popup.show()
        if fade:
            self._fade.start()
