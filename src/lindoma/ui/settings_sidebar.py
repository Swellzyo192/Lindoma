"""Bounded navigation for the settings window."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QPainter, QPalette
from PyQt6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Sequence

    from PyQt6.QtCore import QModelIndex
    from PyQt6.QtGui import QMouseEvent, QResizeEvent

_COMPACT = 56
_MAX_WIDTH = 320
_PAGE_MIN = 308
_ICON = 20
_DELAY = 400
_ICON_NAMES = ("general", "chat", "voice", "performance", "diagnostics")
_ASSETS = Path(__file__).resolve().parents[1] / "assets"


def _icon(name: str, owner: QWidget) -> QIcon:
    source = QIcon(str(_ASSETS / f"settings-{name}.svg"))
    image = source.pixmap(QSize(_ICON, _ICON), owner.devicePixelRatioF())
    with QPainter(image) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(image.rect(), owner.palette().color(QPalette.ColorRole.WindowText))
    return QIcon(image)


class _NavigationItem(QStyledItemDelegate):
    @override
    def initStyleOption(self, option: QStyleOptionViewItem | None, index: QModelIndex) -> None:
        super().initStyleOption(option, index)
        if option is not None and not option.text:
            option.decorationPosition = QStyleOptionViewItem.Position.Top
            option.decorationAlignment = Qt.AlignmentFlag.AlignCenter


class GroupList(QListWidget):
    metrics_changed = pyqtSignal()

    def __init__(self, names: Sequence[str]) -> None:
        super().__init__()
        self.names = tuple(names)
        self.compact = False
        self.setAccessibleName(tr("Раздел настроек", "Settings section"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setIconSize(QSize(_ICON, _ICON))
        self.setMouseTracking(True)
        self.setItemDelegate(_NavigationItem(self))
        self._hover = -1
        self._timer = QTimer(self)
        self._timer.setInterval(_DELAY)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._show_tip)
        for name in self.names:
            item = QListWidgetItem(name, self)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, name)
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        for i, path in enumerate(_ICON_NAMES):
            if item := self.item(i):
                item.setIcon(_icon(path, self))
                item.setSizeHint(QSize(0, max(36, self.fontMetrics().height() + 10)))

    @override
    def changeEvent(self, a0: QEvent | None) -> None:
        super().changeEvent(a0)
        if a0 and a0.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.FontChange,
            QEvent.Type.DevicePixelRatioChange,
        ):
            self._refresh_icons()

        if a0 and a0.type() == QEvent.Type.FontChange:
            self.metrics_changed.emit()

    def set_compact(self, *, compact: bool) -> None:
        if compact == self.compact:
            return
        self.compact = compact
        self._cancel_tip()
        for i, name in enumerate(self.names):
            if item := self.item(i):
                item.setText("" if compact else name)

    def _cancel_tip(self) -> None:
        self._hover = -1
        self._timer.stop()
        QToolTip.hideText()

    @override
    def mouseMoveEvent(self, a0: QMouseEvent | None) -> None:
        super().mouseMoveEvent(a0)
        if a0 is not None and self.compact:
            row = self.indexAt(a0.position().toPoint()).row()
            if row != self._hover:
                self._cancel_tip()
                self._hover = row
                if row >= 0:
                    self._timer.start()

    @override
    def viewportEvent(self, a0: QEvent | None) -> bool:
        if a0 and a0.type() in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide):
            self._cancel_tip()
        return super().viewportEvent(a0)

    def _show_tip(self) -> None:
        item = self.item(self._hover)
        view = self.viewport()
        if item is not None and view is not None and self.compact and self.isVisible():
            rect = self.visualItemRect(item)
            anchor = view.mapToGlobal(QPoint(rect.right() + 6, rect.center().y()))
            QToolTip.showText(anchor, self.names[self._hover], view, rect)


class SettingsSplit(QSplitter):
    def __init__(self, names: Sequence[str], pages: QWidget) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(5)
        self._desired = 200
        self._last_expanded = self._desired
        self.list = GroupList(names)
        self.toggle = QPushButton()
        self.toggle.setIcon(_icon("menu", self.toggle))
        self.toggle.setAccessibleName(tr("Свернуть меню", "Collapse menu"))
        self.toggle.clicked.connect(self._toggle)
        sidebar = QWidget()
        sidebar.setMinimumWidth(_COMPACT)
        sidebar.setMaximumWidth(_MAX_WIDTH)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.addWidget(self.toggle)
        layout.addWidget(self.list, 1)
        self.addWidget(sidebar)
        self.addWidget(pages)
        self.setStretchFactor(1, 1)
        self.splitterMoved.connect(self._drag)
        self.list.metrics_changed.connect(self._fit)

    def _threshold(self) -> int:
        longest = max(self.list.fontMetrics().horizontalAdvance(n) for n in self.list.names)
        return longest + _ICON + 34

    def _toggle(self) -> None:
        self._desired = self._last_expanded if self.list.compact else _COMPACT
        self._fit()

    def _drag(self, position: int, _index: int) -> None:
        width = min(position, _MAX_WIDTH)
        self._desired = width if width >= self._threshold() else _COMPACT
        if self._desired != _COMPACT:
            self._last_expanded = self._desired
        self._fit()

    def _fit(self) -> None:
        available = self.width() - self.handleWidth()
        threshold = self._threshold()
        width = min(max(self._desired, threshold), _MAX_WIDTH, available - _PAGE_MIN)
        compact = self._desired == _COMPACT or width < threshold
        if compact:
            width = _COMPACT
        self.list.set_compact(compact=compact)
        self.toggle.setAccessibleName(
            tr("Развернуть меню", "Expand menu")
            if compact
            else tr("Свернуть меню", "Collapse menu")
        )
        self.toggle.setToolTip(self.toggle.accessibleName())
        self.setSizes([width, max(1, available - width)])

    @override
    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        super().resizeEvent(a0)
        self._fit()

    @override
    def changeEvent(self, a0: QEvent | None) -> None:
        super().changeEvent(a0)
        if a0 and a0.type() in (QEvent.Type.PaletteChange, QEvent.Type.DevicePixelRatioChange):
            self.toggle.setIcon(_icon("menu", self.toggle))
        if a0 and a0.type() == QEvent.Type.FontChange:
            self._fit()
