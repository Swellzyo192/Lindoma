"""Top-level search field and separate, keyboard-accessible settings results."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING
from typing_extensions import override

from PyQt6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QKeyEvent, QPainter, QPen, QPixmap, QResizeEvent
from PyQt6.QtWidgets import QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from lindoma.ui.i18n import tr
from lindoma.ui.settings_search_index import MAX_QUERY
from lindoma.ui.theme import current_palette

if TYPE_CHECKING:
    from lindoma.ui.settings_search_index import SearchEntry


class _ResultsList(QListWidget):
    """Keep two-line result text readable at compact panel widths."""

    def refresh_rows(self) -> None:
        viewport = self.viewport()
        if viewport is None:
            return
        width = max(32, viewport.width() - 24)
        metrics = self.fontMetrics()
        flags = int(Qt.TextFlag.TextWordWrap)
        for row in range(self.count()):
            item = self.item(row)
            if item is not None:
                text_height = metrics.boundingRect(QRect(0, 0, width, 10000), flags, item.text()).height()
                size = QSize(1, max(44, text_height + 16))
                if item.sizeHint() != size:
                    item.setSizeHint(size)

    @override
    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self.refresh_rows()


def _magnifier(color: str, dpr: float) -> QIcon:
    pixmap = QPixmap(round(24 * dpr), round(24 * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawEllipse(QRectF(4, 4, 11, 11))
    painter.drawLine(QPointF(13.5, 13.5), QPointF(20, 20))
    painter.end()
    return QIcon(pixmap)


class SettingsSearch(QWidget):
    query_changed = pyqtSignal(str)
    chosen = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries: tuple[SearchEntry, ...] = ()
        top = QVBoxLayout(self)
        top.setContentsMargins(0, 0, 0, 0)
        self.field = QLineEdit()
        self.field.setProperty("objectName", "settings-search-field")
        self.field.setPlaceholderText(tr("Поиск по настройкам", "Search settings"))
        self.field.setAccessibleName(tr("Поиск по настройкам", "Search settings"))
        self.field.setMaxLength(MAX_QUERY)
        self.field.setClearButtonEnabled(True)
        self.field.setStyleSheet("QLineEdit { border-radius: 8px; padding-top: 7px; padding-bottom: 7px; }")
        self.search_icon = QAction(self.field)
        self.search_icon.setProperty("objectName", "settings-search-icon")
        self.search_icon.setText(tr("Поиск", "Search"))
        self.search_icon.triggered.connect(lambda: self.field.setFocus())
        self.field.addAction(self.search_icon, QLineEdit.ActionPosition.LeadingPosition)
        self.refresh_icon()
        top.addWidget(self.field)

        self.results = QWidget(self)
        self.results.setProperty("objectName", "settings-search-results")
        contents = QVBoxLayout(self.results)
        contents.setContentsMargins(0, 0, 0, 0)
        self.listing = _ResultsList()
        self.listing.setProperty("objectName", "settings-search-result-list")
        self.listing.setAccessibleName(tr("Результаты поиска настроек", "Settings search results"))
        self.listing.setWordWrap(True)
        self.listing.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.listing.setResizeMode(QListView.ResizeMode.Adjust)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        contents.addWidget(self.listing, 1)
        self.no_results = QLabel(tr("Нет совпадений. Попробуйте другое слово.", "No matches. Try another word."))
        self.no_results.setProperty("objectName", "settings-search-no-results")
        self.no_results.setWordWrap(True)
        self.no_results.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        contents.addWidget(self.no_results, 1)
        self.no_results.hide()
        self.results.hide()

        self.field.textChanged.connect(self.query_changed.emit)
        self.listing.itemClicked.connect(self._choose_item)
        self.field.installEventFilter(self)
        self.listing.installEventFilter(self)

    def refresh_icon(self) -> None:
        self.search_icon.setIcon(_magnifier(current_palette().FG_PRIMARY, self.field.devicePixelRatioF()))

    def show_results(self, entries: Sequence[SearchEntry]) -> None:
        self._entries = tuple(entries)
        self.listing.clear()
        for entry in self._entries:
            title = tr(entry.title_ru, entry.title_en)
            path = tr(entry.path_ru, entry.path_en)
            self.listing.addItem(QListWidgetItem(title + "\n" + path))
        self.listing.setVisible(bool(self._entries))
        self.no_results.setVisible(not self._entries)
        if self._entries:
            self.listing.setCurrentRow(0)
            self.listing.refresh_rows()

    def clear(self) -> None:
        self.field.clear()

    def _choose(self, row: int) -> None:
        if 0 <= row < len(self._entries):
            self.chosen.emit(self._entries[row])

    def _choose_item(self, item: QListWidgetItem) -> None:
        self._choose(self.listing.row(item))

    @override
    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if not isinstance(event, QKeyEvent) or event.type() != QEvent.Type.KeyPress:
            return False
        key = event.key()
        if watched not in (self.field, self.listing):
            return False
        if key == Qt.Key.Key_Escape:
            if not self.field.text():
                return False
            self.clear()
            self.field.setFocus()
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._choose(self.listing.currentRow())
            return True
        if watched is self.field and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            if self._entries:
                row = self.listing.currentRow()
                offset = 1 if key == Qt.Key.Key_Down else -1
                self.listing.setCurrentRow(max(0, min(len(self._entries) - 1, row + offset)))
            return True
        return False
