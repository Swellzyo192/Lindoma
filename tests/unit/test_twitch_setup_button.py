"""GUI Twitch-setup button tests: dialog parsing, QProcess args, full flow, stderr.

Covers the four criteria from the step:
- unit: JSON-line parsing -> dialog shows the right device code;
- unit: the button launches QProcess with the ``--gui`` flag;
- integration: device_code -> success -> dialog done + token reloaded from .env;
- edge: script fails -> dialog shows stderr.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

try:
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
except ImportError as exc:  # pragma: no cover - CI without Qt libs
    pytest.skip(f"PyQt6 not usable: {exc}", allow_module_level=True)

from lindoma.ui import simple_mode  # noqa: E402
from lindoma.ui.simple_mode import SimpleModeWindow, TwitchSetupDialog  # noqa: E402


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

    instances: list["FakeProcess"] = []

    def __init__(self, parent=None):
        self.args = None
        self.program = None
        self.stdout = b""
        self.stderr = b""
        self.readyReadStandardOutput = _Signal()
        self.readyReadStandardError = _Signal()
        self.finished = _Signal()
        FakeProcess.instances.append(self)

    def setProgram(self, program):
        self.program = program

    def setArguments(self, args):
        self.args = list(args)

    def start(self):
        pass

    def readAllStandardOutput(self):
        data, self.stdout = self.stdout, b""
        return data

    def readAllStandardError(self):
        data, self.stderr = self.stderr, b""
        return data


@pytest.fixture()
def fake_qprocess(monkeypatch):
    FakeProcess.instances = []
    monkeypatch.setattr(simple_mode, "QProcess", FakeProcess)
    return FakeProcess


@pytest.fixture()
def window(app, fake_qprocess, monkeypatch):
    from lindoma.core import audio_devices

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


def test_button_launches_qprocess_with_gui_flag(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    assert proc.args[:2] == [str(simple_mode.TWITCH_SETUP_SCRIPT), "--gui"]


def test_browser_failure_shows_manual_url(app, monkeypatch):
    monkeypatch.setattr(
        simple_mode, "QDesktopServices",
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


def test_full_flow_success_reloads_token(window, fake_qprocess, monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LINDOMA_TWITCH_TOKEN=***\n", encoding="utf-8")

    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stdout = (
        b'{"type": "device_code", "code": "XYZ789", "url": "https://t/activate"}\n'
    )
    window._on_twitch_stdout()
    dialog = window._twitch_dialog
    assert "XYZ789" in dialog.findChild(QLabel, "twitch_code").text()

    calls: list[bool] = []
    monkeypatch.setattr(
        simple_mode.SimpleModeWindow, "_reload_twitch_token", lambda self: calls.append(True)
    )
    proc.stdout = b'{"type": "success", "token_length": 42}\n'
    window._on_twitch_stdout()
    assert calls == [True], "success должен перезагрузить токен"
    assert "Готово" in dialog.findChild(QLabel, "twitch_status").text()


def test_reload_twitch_token_reads_env(window, monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LINDOMA_TWITCH_TOKEN=tok123\n", encoding="utf-8")
    monkeypatch.delenv("LINDOMA_TWITCH_TOKEN", raising=False)
    import lindoma.core.env as ce
    from lindoma.core.env import ResolveResult
    monkeypatch.setattr(ce, "resolve_twitch_env",
                        lambda path=None: ResolveResult(
                            "primary", env_file, "cid", "tok123", (), {}))

    assert window._reload_twitch_token() == "tok123"


def test_error_line_shown_in_dialog(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stdout = b'{"type": "error", "message": "Timeout"}\n'
    window._on_twitch_stdout()
    status = window._twitch_dialog.findChild(QLabel, "twitch_status")
    assert "Timeout" in status.text()


def test_crash_shows_stderr(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stderr = b"Traceback: boom\n"
    window._on_twitch_stderr()
    window._on_twitch_finished(1, 0)
    status = window._twitch_dialog.findChild(QLabel, "twitch_status")
    assert "boom" in status.text()