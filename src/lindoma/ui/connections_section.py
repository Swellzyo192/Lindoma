"""The settings section with the chat platforms."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from lindoma.ui.cards import Card, label
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain
from lindoma.ui.settings_search import search_terms
from lindoma.ui.style_state import set_style_state

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.ui.twitch_setup import TwitchAccount


class ConnectionsSection(QWidget):
    """Shows the Twitch account of the session and leads to the YouTube stream field."""

    def __init__(self, account: TwitchAccount, show_youtube: Callable[[], None]) -> None:
        super().__init__()
        self._account = account
        self.account = plain(label("", "muted"))
        self.message = plain(label("", "muted"))
        self.message.hide()
        self.twitch_button = QPushButton()
        self.check_button = QPushButton(tr("Проверить вход", "Check the sign-in"))
        self.sign_out_button = QPushButton(tr("Выйти", "Sign out"))
        for button, action in (
            (self.twitch_button, account.configure),
            (self.check_button, account.check),
            (self.sign_out_button, account.sign_out),
        ):
            button.clicked.connect(self.message.hide)
            button.clicked.connect(action)
        account.status_changed.connect(self._sync)
        account.busy_changed.connect(self._sync)
        account.notice.connect(self._show_message)
        self._sync()
        self.youtube_button = QPushButton(tr("Указать эфир", "Enter a stream"))
        self.youtube_button.clicked.connect(show_youtube)
        search_terms(self.twitch_button, "Twitch OAuth вход авторизация аккаунт login sign in")
        search_terms(self.youtube_button, "YouTube ютуб эфир канал stream channel video URL")
        twitch = Card("Twitch")
        twitch.body.addWidget(self.account)
        twitch.body.addWidget(self.message)
        for button in (self.twitch_button, self.check_button, self.sign_out_button):
            twitch.body.addWidget(button)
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

    def _sync(self) -> None:
        self.account.setText(self._account.status.text())
        self.twitch_button.setText(self._account.button.text())
        self.twitch_button.setEnabled(not self._account.busy)
        for button in (self.check_button, self.sign_out_button):
            button.setVisible(self._account.signed_in)
            button.setEnabled(not self._account.busy)

    def _show_message(self, text: str, kind: str) -> None:
        set_style_state(self.message, "role", "warning" if kind == "info" else kind)
        self.message.setText(text)
        self.message.show()
