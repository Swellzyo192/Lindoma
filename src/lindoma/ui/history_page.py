"""The page with the messages that were spoken to the end."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget
from typing_extensions import override

from lindoma.core.message_queue import HISTORY_SIZE
from lindoma.ui.cards import label, name_widget
from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from PyQt6.QtGui import QHideEvent, QShowEvent

    from lindoma.core.message_queue import SpokenMessage
    from lindoma.core.runtime import SimpleModeController

_REFRESH_MS = 500


def _line(spoken: SpokenMessage) -> str:
    message = spoken.message
    spoken_at = time.strftime("%H:%M:%S", time.localtime(spoken.spoken_at))
    text = " ".join(message.message.split())
    return f"{spoken_at}  {message.platform.upper()}  {message.user}: {text}"


class HistoryPage(QWidget):
    """Adds new messages at the bottom, as a chat does; one line of the field is a message."""

    def __init__(self, controller: SimpleModeController) -> None:
        super().__init__()
        self._controller = controller
        self._shown: set[str] = set()
        self.messages = QPlainTextEdit()
        name_widget(self.messages, "spoken-history")
        self.messages.setReadOnly(True)
        self.messages.setMaximumBlockCount(HISTORY_SIZE)
        self.messages.setAccessibleName(tr("Озвученные сообщения", "Spoken messages"))
        self.messages.setPlaceholderText(
            tr("Здесь появятся озвученные сообщения.", "Spoken messages will appear here.")
        )
        self.clear_button = QPushButton(tr("Очистить", "Clear"))
        self.clear_button.clicked.connect(self._clear)
        note = tr(
            "Последние {0} озвученных сообщений. Хранятся до закрытия программы.",
            "The last {0} spoken messages. They are kept until the program closes.",
        )
        top = QHBoxLayout()
        top.addWidget(label(note.format(HISTORY_SIZE), "muted"), 1)
        top.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.messages, 1)
        self._timer = QTimer(self)
        self._timer.setInterval(_REFRESH_MS)
        self._timer.timeout.connect(self.refresh)

    def refresh(self) -> None:
        history = self._controller.spoken_history
        for spoken in history:
            if spoken.message.message_id not in self._shown:
                self.messages.appendPlainText(_line(spoken))
        self._shown = {spoken.message.message_id for spoken in history}
        self.clear_button.setEnabled(bool(history))

    def _clear(self) -> None:
        self._controller.clear_spoken_history()
        self.messages.clear()
        self.refresh()

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        self.refresh()
        self._timer.start()

    @override
    def hideEvent(self, a0: QHideEvent | None) -> None:
        self._timer.stop()
        super().hideEvent(a0)
