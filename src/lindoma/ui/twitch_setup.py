"""Twitch account status and the sign-in dialog that drives ``lindoma.core.setup_twitch``."""

from __future__ import annotations

import json
import os
import sys
import time
from typing import TYPE_CHECKING, Protocol, cast

from PyQt6.QtCore import QProcess, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lindoma.core import env, twitch_credentials
from lindoma.ui.cards import label, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.style_state import set_style_state
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Mapping

TWITCH_SETUP_MODULE = "lindoma.core.setup_twitch"
_READY_SOURCES = ("primary", "legacy", "environment", "windows_vault")
# The helper prints short JSON lines; more than this means a broken child.
_MAX_BUFFER = 16384
_KILL_DELAY_MS = 1000


class Credentials(Protocol):
    """The part of the resolver's result that the interface reads."""

    @property
    def source(self) -> str: ...
    @property
    def client_id(self) -> str | None: ...
    @property
    def token(self) -> str | None: ...
    @property
    def env(self) -> Mapping[str, str]: ...


def _credentials() -> Credentials:
    return cast("Credentials", env.resolve_twitch_env())


def twitch_status_text(res: Credentials) -> str:
    """Describe the credentials found by the resolver."""
    if res.source in _READY_SOURCES:
        return tr("подключено", "connected")
    if res.source == "incomplete":
        return tr(
            ".env неполный: запустите настройку Twitch",
            "The .env file is incomplete: set up Twitch",
        )
    return tr("Twitch не настроен", "Twitch is not set up")


def twitch_reauth_needed(res: Credentials) -> bool:
    """Tell whether the token has expired and cannot be renewed without the user."""
    if res.source not in _READY_SOURCES:
        return False
    try:
        expires = float(res.env.get("LINDOMA_TWITCH_EXPIRES_AT") or 0)
    except ValueError:
        return False
    renewable = bool(res.env.get("LINDOMA_TWITCH_REFRESH_TOKEN"))
    return bool(expires) and time.time() >= expires and not renewable


class TwitchSetupDialog(QDialog):
    """Shows the device code and the progress of the setup process."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Настройка Twitch", "Twitch setup"))
        self.setModal(True)
        self._url = ""
        self._code_label = plain(QLabel())
        name_widget(self._code_label, "twitch_code")
        self._code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label = plain(
            label(tr("Запускаю настройку Twitch…", "Starting Twitch setup…"), "muted")
        )
        name_widget(self._status_label, "twitch_status")
        self._browser_button = QPushButton(tr("Открыть браузер", "Open browser"))
        name_widget(self._browser_button, "twitch_open_browser")
        self._browser_button.setProperty("role", "accent")
        self._browser_button.setEnabled(False)
        self._browser_button.clicked.connect(self._open_browser)
        self._dismiss_button = QPushButton(tr("Отмена", "Cancel"))
        name_widget(self._dismiss_button, "twitch_dismiss")
        self._dismiss_button.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self._dismiss_button)
        actions.addWidget(self._browser_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self._code_label)
        layout.addWidget(self._status_label)
        layout.addLayout(actions)

    def _open_browser(self) -> None:
        if not twitch_credentials.is_twitch_activation_url(self._url):
            return
        if not QDesktopServices.openUrl(QUrl(self._url)):
            text = tr(
                "Браузер не открылся — зайди вручную: {0}",
                "The browser did not open. Go to {0} yourself.",
            )
            self._show(text.format(self._url), "warning")

    def _show(self, text: str, role: str) -> None:
        set_style_state(self._status_label, "role", role)
        self._status_label.setText(text)

    def show_code(self, code: str, url: str) -> None:
        if not twitch_credentials.is_twitch_activation_url(url):
            self.show_error(
                tr("Неподдерживаемый адрес активации Twitch.", "Unsupported activation address.")
            )
            return
        self._url = url
        self._code_label.setText(tr("Код: {0}", "Code: {0}").format(code) + f"\n{url}")
        self._browser_button.setEnabled(True)
        self.show_waiting()

    def show_waiting(self) -> None:
        self.show_status(tr("Ожидание авторизации…", "Waiting for authorization…"))

    def show_status(self, message: str) -> None:
        self._show(message, "muted")

    def show_error(self, message: str) -> None:
        self._finish()
        self._show(tr("Ошибка: {0}", "Error: {0}").format(message), "error")

    def mark_done(self) -> None:
        self._finish()
        self._show(
            tr("Готово — учётные данные сохранены.", "Done. The credentials are saved."), "success"
        )

    def _finish(self) -> None:
        """Drop the one-time code: it is of no use after the setup has ended."""
        self._url = ""
        self._code_label.clear()
        self._browser_button.setEnabled(False)
        self._dismiss_button.setText(tr("Закрыть", "Close"))


class TwitchAccount(QWidget):
    """The account status line with the button that starts the setup."""

    notice = pyqtSignal(str, str)
    busy_changed = pyqtSignal()
    status_changed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.busy = False
        # A running session uses the credentials, so they must not change under it.
        self.locked = False
        self.dialog: TwitchSetupDialog | None = None
        self.process: QProcess | None = None
        self._buffer = b""
        self._failed = False
        self._success_seen = False
        self._bad_protocol = False
        self.status = plain(label("", "muted"))
        self.button = QPushButton(tr("Настроить Twitch", "Set up Twitch"))
        name_widget(self.button, "configure_twitch")
        self.button.setToolTip(
            tooltip(tr("Войти в Twitch по коду в браузере", "Sign in to Twitch with a code"))
        )
        self.button.clicked.connect(self.configure)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.status, 1)
        layout.addWidget(self.button)

    # -- status --------------------------------------------------------------

    def refresh(self) -> None:
        try:
            text = self._describe(_credentials())
        except (OSError, UnicodeError):
            text = tr("Хранилище Twitch недоступно.", "The Twitch storage is unavailable.")
        self.status.setText(text)
        self.status_changed.emit(text)

    @staticmethod
    def _describe(res: Credentials) -> str:
        if twitch_reauth_needed(res):
            return tr("Требуется повторная авторизация Twitch", "Sign in to Twitch again")
        if res.source in _READY_SOURCES:
            return tr("Вход в Twitch настроен", "Twitch sign-in is set up")
        return twitch_status_text(res)

    # -- setup process -------------------------------------------------------

    def configure(self) -> None:
        """Run the setup module without blocking the interface."""
        if self.busy:
            return
        if self.locked:
            text = tr(
                "Остановите чтение чата перед настройкой Twitch.",
                "Stop reading the chat before setting up Twitch.",
            )
            self.notice.emit(text, "info")
            return
        application = self._client_id()
        if application:
            self._launch(application)

    def _client_id(self) -> str:
        try:
            credentials = _credentials()
        except (OSError, UnicodeError):
            text = tr("Не удалось открыть хранилище Twitch.", "Could not open the Twitch storage.")
            self.notice.emit(text, "error")
            return ""
        if credentials.source == "environment":
            self.notice.emit(
                tr(
                    "Twitch настроен через переменные окружения. "
                    "Уберите этот набор перед сменой способа входа.",
                    "Twitch is set up through environment variables. "
                    "Remove them before changing the sign-in method.",
                ),
                "info",
            )
            return ""
        saved = credentials.client_id or os.environ.get("LINDOMA_TWITCH_CLIENT_ID", "")
        return saved.strip() or self._ask_client_id()

    def _ask_client_id(self) -> str:
        entered, accepted = QInputDialog.getText(
            self,
            tr("Настройка Twitch", "Twitch setup"),
            tr(
                "Client ID публичного приложения Twitch (dev.twitch.tv/console/apps):",
                "Client ID of a public Twitch application (dev.twitch.tv/console/apps):",
            ),
        )
        return entered.strip() if accepted else ""

    def _launch(self, client_id: str) -> None:
        self._set_busy(busy=True)
        self._buffer = b""
        self._failed = self._success_seen = self._bad_protocol = False
        self.dialog = TwitchSetupDialog(self)
        self.dialog.rejected.connect(self.cancel)
        process = self.process = QProcess(self)
        process.setProgram(sys.executable or "python")
        process.setArguments(
            [
                *("-m", TWITCH_SETUP_MODULE, "--gui"),
                *("--env-file", str(current().env_file)),
                *("--client-id", client_id),
            ]
        )
        process.readyReadStandardOutput.connect(self.read_output)
        process.readyReadStandardError.connect(self.discard_errors)
        process.finished.connect(self.finish)
        process.errorOccurred.connect(self._process_error)
        process.start()
        self.dialog.show()

    def _set_busy(self, *, busy: bool) -> None:
        self.busy = busy
        self.busy_changed.emit()

    def cancel(self) -> None:
        process = self.process
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            self._failed = True
            process.terminate()
            QTimer.singleShot(_KILL_DELAY_MS, process.kill)

    def _fail(self, message: str) -> None:
        self._failed = True
        if self.dialog is not None:
            self.dialog.show_error(message)

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._fail(
                tr("Не удалось запустить настройку Twitch.", "Could not start the Twitch setup.")
            )
            self._set_busy(busy=False)

    def read_output(self) -> None:
        if self.process is None:
            return
        chunk = self.process.read(_MAX_BUFFER + 1)
        if self._bad_protocol:
            return
        if len(self._buffer) + len(chunk) > _MAX_BUFFER:
            self._buffer = b""
            self._bad_protocol = True
            self._fail(tr("Некорректный ответ программы настройки.", "Unexpected setup output."))
            self.process.kill()
            return
        *lines, self._buffer = (self._buffer + chunk).split(b"\n")
        for line in lines:
            if not self._failed:
                self._handle_line(line)

    def _handle_line(self, line: bytes) -> None:
        try:
            event: object = json.loads(line.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            return
        if isinstance(event, dict):
            self._handle_event(cast("dict[str, object]", event))

    def _handle_event(self, event: dict[str, object]) -> None:
        if self.dialog is None:
            return
        kind = event.get("type")
        if kind == "device_code":
            self.dialog.show_code(str(event.get("code", "")), str(event.get("url", "")))
        elif kind == "polling":
            self.dialog.show_waiting()
        elif kind == "success":
            self._success_seen = True
            self.dialog.show_status(
                tr("Проверяю сохранение учётных данных…", "Checking the saved credentials…")
            )
        elif kind == "error":
            # The child's own message may quote request data, so it is not shown.
            timed_out = str(event.get("message", "")).startswith("Timeout")
            self._fail(
                tr("Timeout: код больше не действует.", "Timeout: the code has expired.")
                if timed_out
                else tr(
                    "Настройка не завершена. Проверьте Client ID и повторите вход.",
                    "The setup did not finish. Check the Client ID and sign in again.",
                )
            )

    def discard_errors(self) -> None:
        """Drain stderr unseen: child exceptions can contain request data."""
        if self.process is not None:
            self.process.readAllStandardError()

    def finish(self, exit_code: int) -> None:
        self.read_output()
        self.discard_errors()
        self._set_busy(busy=False)
        if self._failed or self.dialog is None:
            return
        if exit_code != 0:
            text = tr("Настройка завершилась с кодом {0}.", "The setup exited with code {0}.")
            self.dialog.show_error(text.format(exit_code))
            return
        try:
            stored = self.reload_token() if self._success_seen else None
        except (OSError, UnicodeError):
            stored = None
        self.refresh()
        if stored and stored.strip():
            self.dialog.mark_done()
        else:
            self.dialog.show_error(
                tr(
                    "Не удалось подтвердить сохранение учётных данных.",
                    "Could not confirm that the credentials were saved.",
                )
            )

    @staticmethod
    def reload_token() -> str | None:
        """Read the token back from the storage chosen by the resolver."""
        return _credentials().token
