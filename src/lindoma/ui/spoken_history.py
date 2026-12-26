"""Read-only, in-memory history of completed stream speech; never a source of audio."""

from __future__ import annotations

from typing import TYPE_CHECKING
from PyQt6.QtGui import QShowEvent, QHideEvent

if TYPE_CHECKING:
    from lindoma.core.runtime import SimpleModeController

from datetime import datetime

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListView, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain


class SpokenHistory(QWidget):
    """Render the controller's bounded history; clearing doesn't touch its queue."""

    def __init__(self, controller: SimpleModeController, parent: QWidget | None=None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._signature = None
        self.setObjectName("spokenHistory")
        layout = QVBoxLayout(self)
        heading = plain(QLabel(tr("История озвучки", "Spoken history")))
        heading.setProperty("role", "heading")
        layout.addWidget(heading)
        note = plain(QLabel(tr(
            "Последние 100 полностью озвученных сообщений трансляции. Новые сверху. "
            "История хранится только до закрытия приложения.",
            "The last 100 fully played stream messages, newest first. "
            "History is kept only until the app closes.")))
        note.setWordWrap(True)
        layout.addWidget(note)

        actions = QHBoxLayout()
        self.count = plain(QLabel())
        actions.addWidget(self.count)
        actions.addStretch(1)
        self.clear = QPushButton(tr("Очистить историю", "Clear history"))
        self.clear.setToolTip(tr("Очистить только этот список, не меняя очередь и озвучку.",
                                 "Clear this list only, without affecting the queue or playback."))
        self.clear.clicked.connect(self._clear)
        actions.addWidget(self.clear)
        layout.addLayout(actions)

        self.empty = plain(QLabel(tr("Пока ни одного озвученного сообщения.",
                                      "No messages played yet.")))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty, 1)
        self.items = QListWidget()
        self.items.setObjectName("spokenHistoryList")
        self.items.setAccessibleName(tr("Озвученные сообщения, новые сверху",
                                        "Completed messages, newest first"))
        self.items.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items.setWordWrap(True)
        self.items.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.items.setResizeMode(QListView.ResizeMode.Adjust)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.items, 1)
        self.poll = QTimer(self)
        self.poll.setInterval(500)
        self.poll.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event: QShowEvent | None) -> None:
        super().showEvent(event)
        self.refresh()
        self.poll.start()

    def hideEvent(self, event: QHideEvent | None) -> None:
        self.poll.stop()
        super().hideEvent(event)

    def _clear(self) -> None:
        self._controller.clear_played_history()
        self.refresh()

    def refresh(self) -> None:
        history = getattr(self._controller, "played_history", ())
        recent = list(reversed(history[-100:])) if isinstance(history, (tuple, list)) else []
        signature = tuple(row.message_id for row in recent)
        if signature == self._signature:
            return
        self._signature = signature
        # A reader scrolling back must not be sent to a different message
        # each time a fresh utterance finishes. At the top, follow new speech.
        at_top = self.items.verticalScrollBar().value() == 0
        top = self.items.itemAt(QPoint(2, 2))
        anchor = top.data(Qt.ItemDataRole.UserRole) if top is not None else None
        selected = self.items.currentItem()
        selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected is not None else None
        anchor_item = None
        self.items.clear()
        for row in recent:
            when = datetime.fromtimestamp(row.completed_at).strftime("%H:%M:%S")
            label = f"{when} · {row.platform.upper()} · {row.user}\n{row.message}"
            # QListWidget's default item delegate paints DisplayRole as plain
            # text, not HTML. No link recognition, networking or replay action.
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, row.message_id)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, label)
            self.items.addItem(item)
            if row.message_id == anchor:
                anchor_item = item
            if row.message_id == selected_id:
                self.items.setCurrentItem(item)
        self.items.setVisible(bool(recent))
        self.empty.setVisible(not recent)
        if at_top:
            self.items.scrollToTop()
        elif anchor_item is not None:
            self.items.scrollToItem(anchor_item, QAbstractItemView.ScrollHint.PositionAtTop)
        self.count.setText(tr("Записей: {0} из 100", "Entries: {0} of 100").format(len(recent)))
        self.clear.setEnabled(bool(recent))
