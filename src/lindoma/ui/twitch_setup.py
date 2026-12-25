"""Twitch account status and the sign-in dialog that drives ``lindoma.core.setup_twitch``."""

from __future__ import annotations

import json
import sys
import time
from threading import Thread
from typing import TYPE_CHECKING, Protocol, cast

from PyQt6.QtCore import QProcess, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QGuiApplication
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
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
    from collections.abc import Callable, Mapping

TWITCH_SETUP_MODULE = "lindoma.core.setup_twitch"
_READY_SOURCES = ("primary", "legacy", "environment", "windows_vault")
# The helper prints short JSON lines; more than this means a broken child.
_MAX_BUFFER = 16384
_KILL_DELAY_MS = 1000
_DIALOG_WIDTH = 420
# Codes of lindoma.core.twitch_auth.SignInFailure, which would load an HTTP client here.
_FAILURES = {
    "client_invalid": (
        "Twitch не принял приложение Lindoma. Проверьте Client ID, если задавали свой.",
        "Twitch rejected the application. Check the Client ID if you use your own.",
    ),
    "network": (
        "Нет связи с Twitch. Попробуйте позже.",
        "Could not reach Twitch. Try again later.",
    ),
    "denied": ("Вход отклонён на странице Twitch.", "Access was denied on the Twitch page."),
    "expired": ("Время на вход истекло. Начните заново.", "The sign-in timed out. Start again."),
    "rejected": (
        "Twitch не подтвердил вход. Прежний вход сохранён.",
        "Twitch did not confirm the sign-in. The previous one is kept.",
    ),
    "storage": (
        "Хранилище учётных данных недоступно. Вход не сохранён.",
        "The credential storage is unavailable. The sign-in was not saved.",
    ),
    "callback_unavailable": (
        "Адрес для возврата из браузера занят. Войдите по коду.",
        "The address for the return from the browser is taken. Use a code.",
    ),
    "cancelled": ("Вход прерван.", "The sign-in was interrupted."),
    "unexpected": ("Вход не завершён. Повторите.", "The sign-in did not finish. Try again."),
}


class Credentials(Protocol):
    """The part of the resolver's result that the interface reads."""

    @property
    def source(self) -> str: ...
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


def _check_sign_in() -> tuple[str, str]:
    from lindoma.core.twitch_auth import verify_sign_in

    result = verify_sign_in()
    if result.ok:
        return tr("Twitch подтвердил вход.", "Twitch confirmed the sign-in."), "success"
    texts = {
        "missing": tr("Вход в Twitch не выполнен.", "You are not signed in to Twitch."),
        "reauth_required": tr(
            "Вход устарел. Войдите снова.", "The sign-in expired. Sign in again."
        ),
        "temporary": tr(
            "Нет ответа от Twitch. Попробуйте позже.", "Twitch did not answer. Try again later."
        ),
        "config_error": tr("Хранилище Twitch недоступно.", "The Twitch storage is unavailable."),
    }
    return texts[result.status], "error"


def _sign_out() -> tuple[str, str]:
    from lindoma.core.twitch_auth import sign_out

    try:
        left = sign_out()
    except (OSError, UnicodeError):
        return tr("Хранилище Twitch недоступно.", "The Twitch storage is unavailable."), "error"
    if left == "missing":
        return tr("Вы вышли из Twitch.", "You are signed out of Twitch."), "success"
    text = tr(
        "Сохранённый вход удалён. Остался вход из переменных окружения или старого .env.",
        "The saved sign-in is deleted. Environment variables or an old .env still hold one.",
    )
    return text, "info"


class TwitchSetupDialog(QDialog):
    """Leads through the sign-in: confirmation in the browser, or a code as the second way."""

    code_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Вход в Twitch", "Twitch sign-in"))
        self.setModal(True)
        self.setMinimumWidth(_DIALOG_WIDTH)
        self._url = ""
        self._code_label = plain(QLabel())
        name_widget(self._code_label, "twitch_code")
        self._code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label = plain(label(tr("Готовлю вход…", "Preparing the sign-in…"), "muted"))
        name_widget(self._status_label, "twitch_status")
        self._browser_button = QPushButton(tr("Открыть браузер", "Open browser"))
        name_widget(self._browser_button, "twitch_open_browser")
        self._browser_button.setProperty("role", "accent")
        self._browser_button.setEnabled(False)
        self._browser_button.clicked.connect(self._open_browser)
        self._code_button = QPushButton(tr("Войти по коду", "Use a code"))
        self._code_button.clicked.connect(self.code_requested)
        self._dismiss_button = QPushButton(tr("Отмена", "Cancel"))
        name_widget(self._dismiss_button, "twitch_dismiss")
        self._dismiss_button.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.addWidget(self._code_button)
        actions.addStretch()
        actions.addWidget(self._dismiss_button)
        actions.addWidget(self._browser_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self._code_label)
        layout.addWidget(self._status_label)
        layout.addLayout(actions)

    def _open_browser(self) -> None:
        if not self._url or QDesktopServices.openUrl(QUrl(self._url)):
            return
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._url)
        text = tr(
            "Браузер не открылся. Адрес скопирован, вставьте его в браузер вручную: {0}",
            "The browser did not open. The address is copied, paste it into a browser: {0}",
        )
        # The query of the sign-in page is too long to show.
        self._show(text.format(self._url.partition("?")[0]), "warning")

    def _show(self, text: str, role: str) -> None:
        set_style_state(self._status_label, "role", role)
        self._status_label.setText(text)

    def _accept_url(self, url: str, *, trusted: bool) -> bool:
        if not trusted:
            self.show_error(tr("Неподдерживаемый адрес Twitch.", "Unsupported Twitch address."))
            return False
        self._url = url
        self._browser_button.setEnabled(True)
        return True

    def show_browser(self, url: str) -> None:
        """Open the Twitch page: the user has just asked for it."""
        from lindoma.core.twitch_pkce import AUTHORIZE_URL

        if self._accept_url(url, trusted=url.startswith(f"{AUTHORIZE_URL}?")):
            self.show_status(
                tr(
                    "Подтвердите вход на странице Twitch.",
                    "Confirm the sign-in on the Twitch page.",
                )
            )
            self._open_browser()

    def show_code(self, code: str, url: str) -> None:
        if self._accept_url(url, trusted=twitch_credentials.is_twitch_activation_url(url)):
            self._code_label.setText(tr("Код: {0}", "Code: {0}").format(code) + f"\n{url}")
            self.show_waiting()

    def show_waiting(self) -> None:
        self.show_status(tr("Ожидание авторизации…", "Waiting for authorization…"))

    def show_status(self, message: str) -> None:
        self._show(message, "muted")

    def switch_to_code(self) -> None:
        self._forget_url()
        self._code_button.hide()
        self._dismiss_button.setText(tr("Отмена", "Cancel"))
        self.show_status(tr("Получаю код…", "Requesting a code…"))

    def show_error(self, message: str) -> None:
        self._finish()
        self._show(tr("Ошибка: {0}", "Error: {0}").format(message), "error")

    def mark_done(self) -> None:
        self._finish()
        self._code_button.hide()
        self._show(
            tr("Готово, вы вошли в Twitch.", "Done, you are signed in to Twitch."), "success"
        )

    def _forget_url(self) -> None:
        self._url = ""
        self._code_label.clear()
        self._browser_button.setEnabled(False)

    def _finish(self) -> None:
        self._forget_url()
        self._dismiss_button.setText(tr("Закрыть", "Close"))


class TwitchAccount(QWidget):
    """The account status line with the sign-in button; also checks and ends the sign-in."""

    notice = pyqtSignal(str, str)
    busy_changed = pyqtSignal()
    status_changed = pyqtSignal(str)
    _answered = pyqtSignal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.busy = False
        # A thread is changing or checking the credentials; it ends within the network timeouts.
        self.asking = False
        # A running session uses the credentials, so they must not change under it.
        self.locked = False
        self.signed_in = False
        self.dialog: TwitchSetupDialog | None = None
        self.process: QProcess | None = None
        self._buffer = b""
        self._failed = False
        self._success_seen = False
        self._bad_protocol = False
        self._code_wanted = False
        self.status = plain(label("", "muted"))
        self.button = QPushButton(tr("Войти в Twitch", "Sign in to Twitch"))
        name_widget(self.button, "configure_twitch")
        self.button.setToolTip(
            tooltip(
                tr(
                    "Подтвердить вход в браузере. Пароль вводится только на сайте Twitch.",
                    "Confirm the sign-in in the browser. The password is typed only on Twitch.",
                )
            )
        )
        self.button.clicked.connect(self.configure)
        self._answered.connect(self._show_answer)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.status, 1)
        layout.addWidget(self.button)

    # -- status --------------------------------------------------------------

    def refresh(self) -> None:
        try:
            found = _credentials()
        except (OSError, UnicodeError):
            self.signed_in = False
            text = tr("Хранилище Twitch недоступно.", "The Twitch storage is unavailable.")
        else:
            self.signed_in = found.source in _READY_SOURCES
            text = self._describe(found)
        self.button.setText(
            tr("Сменить аккаунт", "Change account")
            if self.signed_in
            else tr("Войти в Twitch", "Sign in to Twitch")
        )
        self.status.setText(text)
        self.status_changed.emit(text)

    @staticmethod
    def _describe(res: Credentials) -> str:
        if twitch_reauth_needed(res):
            return tr("Требуется повторная авторизация Twitch", "Sign in to Twitch again")
        if res.source not in _READY_SOURCES:
            return twitch_status_text(res)
        login = res.env.get(twitch_credentials.LOGIN_KEY)
        if login:
            return tr("Вы вошли как {0}", "Signed in as {0}").format(login)
        return tr("Вход в Twitch настроен", "Twitch sign-in is set up")

    # -- check and sign-out --------------------------------------------------

    def _available(self) -> bool:
        if self.locked:
            text = tr(
                "Остановите чтение чата, чтобы изменить вход в Twitch.",
                "Stop reading the chat to change the Twitch sign-in.",
            )
            self.notice.emit(text, "info")
        return not self.busy and not self.locked

    def check(self) -> None:
        self._ask(_check_sign_in)

    def sign_out(self) -> None:
        self._ask(_sign_out)

    def _ask(self, question: Callable[[], tuple[str, str]]) -> None:
        """Run a call that waits for the network or for a file lock in its own thread."""
        if not self._available():
            return

        def work() -> None:
            answer = (
                tr("Хранилище Twitch недоступно.", "The Twitch storage is unavailable."),
                "error",
            )
            try:
                answer = question()
            finally:
                self._answered.emit(*answer)

        self.asking = True
        self._set_busy(busy=True)
        Thread(target=work, daemon=True, name="lindoma-twitch-account").start()

    def _show_answer(self, text: str, kind: str) -> None:
        self.asking = False
        self._set_busy(busy=False)
        self.refresh()
        self.notice.emit(text, kind)

    # -- setup process -------------------------------------------------------

    def configure(self) -> None:
        """Sign in through the browser without blocking the interface."""
        if not self._available() or self._set_by_environment():
            return
        self._code_wanted = False
        self.dialog = TwitchSetupDialog(self)
        self.dialog.rejected.connect(self.cancel)
        self.dialog.code_requested.connect(self._use_code)
        self._launch("browser")
        self.dialog.show()

    def _set_by_environment(self) -> bool:
        try:
            source = _credentials().source
        except (OSError, UnicodeError):
            text = tr("Не удалось открыть хранилище Twitch.", "Could not open the Twitch storage.")
            self.notice.emit(text, "error")
            return True
        if source != "environment":
            return False
        self.notice.emit(
            tr(
                "Twitch настроен через переменные окружения. "
                "Уберите этот набор перед сменой способа входа.",
                "Twitch is set up through environment variables. "
                "Remove them before changing the sign-in method.",
            ),
            "info",
        )
        return True

    def _use_code(self) -> None:
        """Replace the browser sign-in; its process has to end first."""
        if self.dialog is not None:
            self.dialog.switch_to_code()
        if self.busy:
            self._code_wanted = True
            self.cancel()
        else:
            self._launch("device")

    def _launch(self, flow: str) -> None:
        self._set_busy(busy=True)
        self._buffer = b""
        self._failed = self._success_seen = self._bad_protocol = False
        process = self.process = QProcess(self)
        process.setProgram(sys.executable or "python")
        process.setArguments(
            [
                *("-m", TWITCH_SETUP_MODULE, "--gui"),
                *("--flow", flow),
                *("--env-file", str(current().env_file)),
            ]
        )
        process.readyReadStandardOutput.connect(self.read_output)
        process.readyReadStandardError.connect(self.discard_errors)
        process.finished.connect(self.finish)
        process.errorOccurred.connect(self._process_error)
        process.start()

    def _set_busy(self, *, busy: bool) -> None:
        self.busy = busy
        self.busy_changed.emit()

    def cancel(self) -> None:
        """Stop the setup process, for example when the dialog or the window closes."""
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
        if kind == "browser":
            self.dialog.show_browser(str(event.get("url", "")))
        elif kind == "device_code":
            self.dialog.show_code(str(event.get("code", "")), str(event.get("url", "")))
        elif kind == "polling":
            self.dialog.show_waiting()
        elif kind == "success":
            self._success_seen = True
            self.dialog.show_status(
                tr("Проверяю сохранение учётных данных…", "Checking the saved credentials…")
            )
        elif kind == "error":
            code = str(event.get("code", ""))
            self._fail(tr(*_FAILURES.get(code, _FAILURES["unexpected"])))

    def discard_errors(self) -> None:
        """Drain stderr unseen: child exceptions can contain request data."""
        if self.process is not None:
            self.process.readAllStandardError()

    def finish(self, exit_code: int) -> None:
        self.read_output()
        self.discard_errors()
        self._set_busy(busy=False)
        if self._code_wanted:
            self._code_wanted = False
            self._launch("device")
            return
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
