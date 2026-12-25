"""The settings section with the chat platforms."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from lindoma.ui.cards import Card, label
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.ui.twitch_setup import TwitchAccount


class ConnectionsSection(QWidget):
    """Shows the Twitch account of the session and leads to the YouTube stream field."""

    def __init__(self, account: TwitchAccount, show_youtube: Callable[[], None]) -> None:
        super().__init__()
        self.account = plain(label(account.status.text(), "muted"))
        account.status_changed.connect(self.account.setText)
        self.message = plain(label("", "warning"))
        self.message.hide()
        account.notice.connect(self._show_message)
        self.twitch_button = QPushButton(account.button.text())
        self.twitch_button.clicked.connect(self.message.hide)
        self.twitch_button.clicked.connect(account.configure)
        self.youtube_button = QPushButton(tr("Указать эфир", "Enter a stream"))
        self.youtube_button.clicked.connect(show_youtube)
        twitch = Card("Twitch")
        for widget in (self.account, self.message, self.twitch_button):
            twitch.body.addWidget(widget)
        youtube = Card("YouTube")
        hint = tr(
            "Вход не нужен: достаточно ссылки на эфир.",
            "No sign-in is needed: a stream link is enough.",
        )
        youtube.body.addWidget(label(hint, "muted"))
        youtube.body.addWidget(self.youtube_button)
        layout = QVBoxLayout(self)
        layout.addWidget(twitch)
        layout.addWidget(youtube)
        layout.addStretch()

    def _show_message(self, text: str) -> None:
        self.message.setText(text)
        self.message.show()
