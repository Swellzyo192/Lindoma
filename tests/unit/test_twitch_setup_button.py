"""GUI Twitch-setup button tests: dialog parsing, QProcess args, full flow, stderr.

Covers the four criteria from the step:
- unit: JSON-line parsing -> dialog shows the right device code;
- unit: the button launches QProcess with the ``--gui`` flag;
- integration: device_code -> success -> dialog done + token reloaded from .env;
- edge: script fails -> dialog shows stderr.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

try:
    from PyQt6.QtCore import QEvent, QProcess, Qt, QUrl
    from PyQt6.QtGui import QDesktopServices, QKeyEvent
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
except ImportError as exc:  # pragma: no cover - CI without Qt libs
    pytest.skip(f"PyQt6 not usable: {exc}", allow_module_level=True)

from stream_session import wait_for

from lindoma.core import twitch_auth
from lindoma.core.twitch_auth import SignInFailure
from lindoma.core.twitch_pkce import AUTHORIZE_URL, PROJECT_CLIENT_ID, REDIRECT_URI
from lindoma.ui import twitch_setup
from lindoma.ui.simple_mode import SimpleModeWindow, TwitchSetupDialog

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


class _Signal:
    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def emit(self, *args):
        for slot in self._slots:
            slot(*args)


class FakeProcess:
    """Stand-in for QProcess recording args and replaying canned IO."""

    instances: list[FakeProcess] = []
    ProcessState = QProcess.ProcessState

    def __init__(self, parent=None):
        self.args: list[str] = []
        self.program = None
        self.terminated = False
        self.stdout = b""
        self.stderr = b""
        self.readyReadStandardOutput = _Signal()
        self.readyReadStandardError = _Signal()
        self.finished = _Signal()
        self.errorOccurred = _Signal()
        FakeProcess.instances.append(self)

    def setProgram(self, program):
        self.program = program

    def setArguments(self, args):
        self.args = list(args)

    def start(self):
        pass

    def read(self, _limit: int) -> bytes:
        data, self.stdout = self.stdout, b""
        return data

    def state(self) -> object:
        return QProcess.ProcessState.Running

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.stdout = b""

    def readAllStandardError(self):
        data, self.stderr = self.stderr, b""
        return data


def _dialog(window: SimpleModeWindow) -> TwitchSetupDialog:
    dialog = window.twitch.dialog
    assert dialog is not None
    return dialog


@pytest.fixture
def fake_qprocess(monkeypatch: pytest.MonkeyPatch) -> type[FakeProcess]:
    FakeProcess.instances = []
    monkeypatch.setattr(twitch_setup, "QProcess", FakeProcess)
    return FakeProcess


@pytest.fixture
def window(app, fake_qprocess, monkeypatch):
    from lindoma.core import audio_devices

    monkeypatch.setenv("LINDOMA_TWITCH_CLIENT_ID", "fake-public-app")
    monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda *a, **k: [])
    return SimpleModeWindow(MagicMock())


def test_dialog_shows_device_code(app):
    dialog = TwitchSetupDialog()
    dialog.show_code("ABC123", "https://www.twitch.tv/activate")
    code_label = dialog.findChild(QLabel, "twitch_code")
    assert "ABC123" in code_label.text()
    assert "https://www.twitch.tv/activate" in code_label.text()
    browser = dialog.findChild(QPushButton, "twitch_open_browser")
    assert browser.isEnabled()


def test_button_launches_qprocess_with_gui_flag(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    assert proc.args[:3] == ["-m", twitch_setup.TWITCH_SETUP_MODULE, "--gui"]


def test_browser_failure_shows_manual_url(app, monkeypatch):
    monkeypatch.setattr(
        twitch_setup,
        "QDesktopServices",
        type("DS", (), {"openUrl": staticmethod(lambda url: False)}),
    )
    dialog = TwitchSetupDialog()
    dialog.show_code("ABC123", "https://www.twitch.tv/activate")
    dialog.findChild(QPushButton, "twitch_open_browser").click()
    status = dialog.findChild(QLabel, "twitch_status")
    assert "Браузер не открылся" in status.text()
    assert "https://www.twitch.tv/activate" in status.text()


def test_qprocess_args_contain_env_file(window, fake_qprocess, monkeypatch):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    args = proc.args
    assert "--env-file" in args
    idx = args.index("--env-file")
    assert args[idx + 1].endswith(".env")


def test_full_flow_success_reloads_token(
    window: SimpleModeWindow,
    fake_qprocess: type[FakeProcess],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LINDOMA_TWITCH_TOKEN=***\n", encoding="utf-8")

    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stdout = (
        b'{"type": "device_code", "code": "XYZ789", "url": "https://www.twitch.tv/activate"}\n'
    )
    window.twitch.read_output()
    dialog = _dialog(window)
    assert "XYZ789" in dialog._code_label.text()

    calls: list[bool] = []
    monkeypatch.setattr(
        window.twitch,
        "reload_token",
        lambda: calls.append(True) or "verified-token",
    )
    proc.stdout = b'{"type": "success", "token_length": 42}\n'
    window.twitch.read_output()
    window.twitch.finish(0)
    assert calls == [True], "success должен перезагрузить токен"
    assert "Готово" in dialog._status_label.text()


def test_reload_twitch_token_reads_env(
    window: SimpleModeWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LINDOMA_TWITCH_TOKEN=tok123\n", encoding="utf-8")
    monkeypatch.delenv("LINDOMA_TWITCH_TOKEN", raising=False)
    import lindoma.core.env as ce
    from lindoma.core.env import ResolveResult

    monkeypatch.setattr(
        ce,
        "resolve_twitch_env",
        lambda path=None: ResolveResult("primary", env_file, "cid", "tok123", (), {}),
    )

    assert window.twitch.reload_token() == "tok123"


def test_error_line_shown_in_dialog(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stdout = b'{"type": "error", "code": "expired"}\n'
    window.twitch.read_output()
    status = _dialog(window)._status_label
    assert "Время на вход истекло" in status.text()


def test_crash_does_not_show_raw_stderr(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stderr = b"Traceback: boom\n"
    window.twitch.discard_errors()
    window.twitch.finish(1)
    status = _dialog(window)._status_label
    assert "boom" not in status.text()
    assert "1" in status.text()


def test_json_line_split_inside_utf8(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    data = '{"type":"polling","message":"Ждём"}\n'.encode()
    split = data.index("Ж".encode()) + 1
    proc.stdout = data[:split]
    window.twitch.read_output()
    proc.stdout = data[split:]
    window.twitch.read_output()
    assert _dialog(window)._status_label.text() == "Ожидание авторизации…"


def _emit(window: SimpleModeWindow, process: FakeProcess, **event: object) -> None:
    process.stdout = json.dumps(event).encode() + b"\n"
    window.twitch.read_output()


def test_first_sign_in_uses_the_browser_and_asks_for_no_client_id(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[QUrl] = []

    def open_url(url: QUrl) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    monkeypatch.delenv("LINDOMA_TWITCH_CLIENT_ID")
    window._twitch_button.click()
    process = fake_qprocess.instances[-1]
    assert process.args[3:5] == ["--flow", "browser"]
    assert "--client-id" not in process.args
    _emit(window, process, type="browser", url=f"{AUTHORIZE_URL}?state=1")
    assert opened == [QUrl(f"{AUTHORIZE_URL}?state=1")]
    assert "Подтвердите вход" in _dialog(window)._status_label.text()


def test_foreign_sign_in_page_is_not_opened(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[object] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", opened.append)
    window._twitch_button.click()
    _emit(window, fake_qprocess.instances[-1], type="browser", url=f"{AUTHORIZE_URL}.evil.example")
    assert not opened
    assert "Неподдерживаемый адрес" in _dialog(window)._status_label.text()


def test_code_replaces_the_browser_after_its_process_has_ended(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    browser = fake_qprocess.instances[-1]
    _dialog(window)._code_button.click()
    assert browser.terminated
    assert fake_qprocess.instances == [browser]
    window.twitch.finish(1)
    device = fake_qprocess.instances[-1]
    assert device.args[3:5] == ["--flow", "device"]
    _emit(window, device, type="device_code", code="AB12", url="https://www.twitch.tv/activate")
    assert "AB12" in _dialog(window)._code_label.text()


def _start_device_flow(window: SimpleModeWindow, fake_qprocess: type[FakeProcess]) -> FakeProcess:
    window._twitch_button.click()
    _dialog(window)._code_button.click()
    window.twitch.finish(1)
    return fake_qprocess.instances[-1]


def test_code_is_copied_and_counts_down(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 100.0
    monkeypatch.setattr(twitch_setup.time, "monotonic", lambda: now)
    device = _start_device_flow(window, fake_qprocess)
    url = "https://www.twitch.tv/activate"
    _emit(window, device, type="device_code", code="AB12", url=url, expires_in=1800)
    dialog = _dialog(window)
    assert dialog._device_code.time_left.text() == "Код действует ещё 30:00"
    now = 1795.0
    dialog._device_code.clock.timeout.emit()
    assert dialog._device_code.time_left.text() == "Код действует ещё 1:45"
    dialog._device_code.copy_button.click()
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    assert clipboard.text() == "AB12"


def test_expired_code_is_replaced(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    device = _start_device_flow(window, fake_qprocess)
    url = "https://www.twitch.tv/activate"
    _emit(window, device, type="device_code", code="OLD1", url=url, expires_in=1800)
    _emit(window, device, type="error", code="expired")
    assert not _dialog(window)._device_code.clock.isActive()
    assert _dialog(window)._device_code.isHidden()
    window.twitch.finish(1)
    second = fake_qprocess.instances[-1]
    assert second is not device
    assert second.args[3:5] == ["--flow", "device"]
    _emit(window, second, type="device_code", code="NEW2", url=url, expires_in=1800)
    assert "NEW2" in _dialog(window)._code_label.text()


def test_closed_dialog_starts_no_other_sign_in(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    _dialog(window)._code_button.click()
    _dialog(window).reject()
    window.twitch.finish(1)
    assert len(fake_qprocess.instances) == 1
    assert not window.twitch.busy


def test_own_client_id_restarts_the_browser_sign_in(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    dialog = _dialog(window)
    dialog._own_app_button.click()
    form = dialog._own_app
    form.field.setText("--flow x")
    assert not form.submit_button.isEnabled()
    form.field.setText(" abc123 ")
    enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(form.field, enter)
    window.twitch.finish(1)
    process = fake_qprocess.instances[-1]
    assert process.args[3:5] == ["--flow", "browser"]
    assert process.args[-2:] == ["--client-id", "abc123"]
    dialog._code_button.click()
    window.twitch.finish(1)
    device = fake_qprocess.instances[-1]
    assert device.args[3:5] == ["--flow", "device"]
    assert device.args[-2:] == ["--client-id", "abc123"]


@pytest.mark.usefixtures("app")
@pytest.mark.parametrize(("saved", "shown"), [("mine1", "mine1"), (PROJECT_CLIENT_ID, "")])
def test_own_application_of_the_last_sign_in_is_offered(saved: str, shown: str) -> None:
    dialog = TwitchSetupDialog(client_id=saved)
    form = dialog._own_app
    assert form.field.text() == shown
    form.copy_button.click()
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    assert clipboard.text() == REDIRECT_URI


def test_code_is_offered_when_the_return_address_is_taken(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    _emit(window, fake_qprocess.instances[-1], type="error", code="callback_unavailable")
    window.twitch.finish(1)
    assert "Войдите по коду" in _dialog(window)._status_label.text()
    _dialog(window)._code_button.click()
    assert fake_qprocess.instances[-1].args[3:5] == ["--flow", "device"]


def test_every_failure_of_the_sign_in_has_a_text() -> None:
    assert set(twitch_setup._FAILURES) == set(SignInFailure)


@pytest.mark.parametrize(
    ("status", "text"),
    [
        ("ok", "подтвердил"),
        ("missing", "не выполнен"),
        ("reauth_required", "Войдите снова"),
        ("temporary", "позже"),
        ("config_error", "недоступно"),
    ],
)
def test_check_reports_the_answer_of_twitch(
    window: SimpleModeWindow, monkeypatch: pytest.MonkeyPatch, status: str, text: str
) -> None:
    result = twitch_auth.AuthResult(ok=status == "ok", status=status)
    monkeypatch.setattr(twitch_auth, "verify_sign_in", lambda: result)
    window.twitch.check()
    assert window.twitch.asking
    _wait_for_answer(window)
    assert text in window._status_label.text()


@pytest.mark.parametrize(("left", "text"), [("missing", "Вы вышли"), ("environment", "Остался")])
def test_sign_out_tells_about_other_credentials(
    window: SimpleModeWindow, monkeypatch: pytest.MonkeyPatch, left: str, text: str
) -> None:
    monkeypatch.setattr(twitch_auth, "sign_out", lambda: left)
    window.twitch.sign_out()
    _wait_for_answer(window)
    assert text in window._status_label.text()


def test_unreadable_storage_ends_the_sign_out(
    window: SimpleModeWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(twitch_auth, "sign_out", MagicMock(side_effect=OSError))
    window.twitch.sign_out()
    _wait_for_answer(window)
    assert "недоступно" in window._status_label.text()


def _wait_for_answer(window: SimpleModeWindow) -> None:
    def answered() -> bool:
        QApplication.processEvents()
        return not window.twitch.busy

    assert wait_for(answered)


def test_dialog_never_opens_unapproved_activation_url(app, monkeypatch):
    attempted = []
    monkeypatch.setattr(
        twitch_setup,
        "QDesktopServices",
        type("DS", (), {"openUrl": staticmethod(lambda url: attempted.append(url))}),
    )
    dialog = TwitchSetupDialog()
    dialog.show_code("ABC123", "https://not-twitch.example/activate")
    assert not dialog.findChild(QPushButton, "twitch_open_browser").isEnabled()
    dialog._open_browser()
    assert attempted == []


@pytest.mark.parametrize("blob", [b'{"type":"success"}\n', b""])
def test_success_without_readable_token_is_not_success(
    window: SimpleModeWindow,
    fake_qprocess: type[FakeProcess],
    monkeypatch: pytest.MonkeyPatch,
    blob: bytes,
) -> None:
    window._twitch_button.click()
    monkeypatch.setattr(window.twitch, "reload_token", lambda: None)
    fake_qprocess.instances[-1].stdout = blob
    window.twitch.finish(0)
    assert "Не удалось подтвердить" in _dialog(window)._status_label.text()


def test_oversize_child_line_fails_closed(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess]
) -> None:
    window._twitch_button.click()
    fake_qprocess.instances[-1].stdout = b"A" * 17000
    window.twitch.read_output()
    assert window.twitch._buffer == b""
    assert window.twitch._bad_protocol


def test_button_opens_the_setup_dialog(window: SimpleModeWindow) -> None:
    window._twitch_button.click()
    assert _dialog(window).isVisible()
    _dialog(window).hide()


def test_dialog_refuses_a_foreign_activation_address(app: QApplication) -> None:
    dialog = TwitchSetupDialog()
    dialog.show_code("ABC123", "https://twitch.example.com/activate")
    app.processEvents()
    assert "Неподдерживаемый адрес" in dialog._status_label.text()
    assert not dialog._code_label.text()
    assert not dialog._browser_button.isEnabled()
