"""GUI Twitch-setup button tests: dialog parsing, QProcess args, full flow, stderr.

Covers the four criteria from the step:
- unit: JSON-line parsing -> dialog shows the right device code;
- unit: the button launches QProcess with the ``--gui`` flag;
- integration: device_code -> success -> dialog done + token reloaded from .env;
- edge: script fails -> dialog shows stderr.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

try:
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
except ImportError as exc:  # pragma: no cover - CI without Qt libs
    pytest.skip(f"PyQt6 not usable: {exc}", allow_module_level=True)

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

    def __init__(self, parent=None):
        self.args: list[str] = []
        self.program = None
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
    proc.stdout = b'{"type": "error", "message": "Timeout"}\n'
    window.twitch.read_output()
    status = _dialog(window)._status_label
    assert "Timeout" in status.text()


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


def test_first_run_prompts_for_client_id(
    window: SimpleModeWindow, fake_qprocess: type[FakeProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    from lindoma.core import env

    monkeypatch.delenv("LINDOMA_TWITCH_CLIENT_ID")
    monkeypatch.setattr(
        env, "resolve_twitch_env", lambda: env.ResolveResult("missing", None, None, None, (), {})
    )
    monkeypatch.setattr(
        twitch_setup.QInputDialog, "getText", MagicMock(return_value=("entered-id", True))
    )
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    assert proc.args[-2:] == ["--client-id", "entered-id"]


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
