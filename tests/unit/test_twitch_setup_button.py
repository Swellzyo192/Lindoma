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

from lindoma.ui import simple_mode
from lindoma.ui.simple_mode import SimpleModeWindow, TwitchSetupDialog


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
        self.args = None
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

    def readAllStandardOutput(self):
        data, self.stdout = self.stdout, b""
        return data

    def readAllStandardError(self):
        data, self.stderr = self.stderr, b""
        return data


@pytest.fixture
def fake_qprocess(monkeypatch):
    FakeProcess.instances = []
    monkeypatch.setattr(simple_mode, "QProcess", FakeProcess)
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


def test_button_launches_qprocess_with_gui_flag(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    assert proc.args[:5] == ["-X", "utf8", "-m", simple_mode.TWITCH_SETUP_MODULE, "--gui"]


def test_browser_failure_shows_manual_url(app, monkeypatch):
    monkeypatch.setattr(
        simple_mode,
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
    assert "--settings-file" in args
    assert args[args.index("--settings-file") + 1] == str(simple_mode.current().settings_file)
    assert "--env-file" in args
    idx = args.index("--env-file")
    assert args[idx + 1].endswith(".env")


def test_full_flow_success_reloads_token(window, fake_qprocess, monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LINDOMA_TWITCH_TOKEN=***\n", encoding="utf-8")

    window._device_login.click()
    proc = fake_qprocess.instances[-1]
    assert proc.args[proc.args.index("--flow") + 1] == "device"
    proc.stdout = (
        b'{"type": "device_code", "code": "XYZ789", "url": "https://www.twitch.tv/activate"}\n'
    )
    window._on_twitch_stdout()
    dialog = window._twitch_dialog
    assert "XYZ789" in dialog.findChild(QLabel, "twitch_code").text()

    calls: list[bool] = []
    monkeypatch.setattr(
        simple_mode.SimpleModeWindow,
        "_reload_twitch_token",
        lambda self: calls.append(True) or "verified-token",
    )
    from lindoma.core import env, twitch_credentials

    monkeypatch.setattr(
        env,
        "resolve_twitch_env",
        lambda: env.ResolveResult(
            "primary",
            env_file,
            "test-app",
            "verified-token",
            (),
            {twitch_credentials.LOGIN_KEY: "testuser"},
        ),
    )
    proc.stdout = b'{"type":"success","action":"authorize","verified":true,"login":"testuser"}\n'
    window._on_twitch_stdout()
    window._on_twitch_finished(0, 0)
    assert calls == [True]
    assert not dialog.isVisible() and dialog.result() == dialog.DialogCode.Accepted
    assert "@testuser" in window._auth_label.text()
    assert "Чат ещё не подключён" in window._status_label.text()
    assert not window._running


def test_reload_twitch_token_reads_env(window, monkeypatch, tmp_path):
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

    assert window._reload_twitch_token() == "tok123"


def test_error_line_shown_in_dialog(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stdout = b'{"type": "error", "message": "Timeout"}\n'
    window._on_twitch_stdout()
    status = window._twitch_dialog.findChild(QLabel, "twitch_status")
    assert "Timeout" in status.text()


def test_crash_does_not_show_raw_stderr(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    proc.stderr = b"Traceback: boom\n"
    window._on_twitch_stderr()
    window._on_twitch_finished(1, 0)
    status = window._twitch_dialog.findChild(QLabel, "twitch_status")
    assert "boom" not in status.text()
    assert "1" in status.text()


def test_json_line_split_inside_utf8(window, fake_qprocess):
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    data = '{"type":"polling","message":"Ждём"}\n'.encode()
    split = data.index("Ж".encode()) + 1
    proc.stdout = data[:split]
    window._on_twitch_stdout()
    proc.stdout = data[split:]
    window._on_twitch_stdout()
    assert window._twitch_dialog._status_label.text() == "Ожидание авторизации…"


def test_first_run_uses_project_id_without_prompt(window, fake_qprocess, monkeypatch):
    from lindoma.core import env

    monkeypatch.delenv("LINDOMA_TWITCH_CLIENT_ID")
    monkeypatch.setattr(
        env, "resolve_twitch_env", lambda: env.ResolveResult("missing", None, None, None, (), {})
    )
    from lindoma.core.twitch_pkce import PROJECT_CLIENT_ID

    monkeypatch.setattr(
        window, "_ask_twitch_client_id", lambda *args: pytest.fail("unexpected prompt")
    )
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    assert proc.args[-4:] == ["--flow", "pkce", "--client-id", PROJECT_CLIENT_ID]


def test_dialog_never_opens_unapproved_activation_url(app, monkeypatch):
    attempted = []
    monkeypatch.setattr(
        simple_mode,
        "QDesktopServices",
        type("DS", (), {"openUrl": staticmethod(lambda url: attempted.append(url))}),
    )
    dialog = TwitchSetupDialog()
    dialog.show_code("ABC123", "https://not-twitch.example/activate")
    assert not dialog.findChild(QPushButton, "twitch_open_browser").isEnabled()
    dialog._open_browser()
    assert attempted == []


@pytest.mark.parametrize("blob", [b'{"type":"success"}\n', b""])
def test_success_without_readable_token_is_not_success(window, fake_qprocess, monkeypatch, blob):
    window._twitch_button.click()
    monkeypatch.setattr(window, "_reload_twitch_token", lambda: None)
    fake_qprocess.instances[-1].stdout = blob
    window._on_twitch_finished(0, 0)
    assert "Не удалось подтвердить" in window._twitch_dialog._status_label.text()


def test_oversize_child_line_fails_closed(window, fake_qprocess):
    window._twitch_button.click()
    fake_qprocess.instances[-1].stdout = b"A" * 17000
    window._on_twitch_stdout()
    assert window._twitch_stdout_buffer == b""
    assert window._twitch_bad_protocol


def test_switch_platform_hides_twitch_actions_and_deep_link_restores(window):
    window.open_youtube_connection()
    assert window._twitch_button.isHidden()
    window.open_twitch_connection()
    assert window._platform_combo.currentData() == "twitch"
    assert not window._twitch_button.isHidden()
    assert window.twitch_connection_summary() == window._auth_label.text()


def test_copy_code_and_clear_expiry_on_success(app):
    dialog = TwitchSetupDialog()
    dialog.show_code("APPTEST", "https://www.twitch.tv/activate", 120)
    assert dialog._ttl.text()
    dialog._copy_button.click()
    assert app.clipboard().text() == "APPTEST"
    dialog.mark_done()
    assert not dialog._copy_button.isEnabled() and not dialog._ttl.text()


def test_verify_expired_refreshable_does_not_disable_stream_start(
    window, fake_qprocess, monkeypatch, tmp_path
):
    from lindoma.core import env

    dummy = env.ResolveResult(
        "primary",
        tmp_path / ".env",
        "test-cid",
        "fixture",
        (),
        {"LINDOMA_TWITCH_REFRESH_TOKEN": "fixture", "LINDOMA_TWITCH_LOGIN": "tester"},
    )
    monkeypatch.setattr(env, "resolve_twitch_env", lambda: dummy)
    window.refresh_connection_policy()
    assert "@tester" in window.twitch_connection_summary() and window._account_configured
    window._account_operation("verify")
    proc = fake_qprocess.instances[-1]
    assert proc.args[-2:] == ["--action", "verify"]
    proc.stdout = b'{"type":"error","code":"expired","message":"secret-text"}\n'
    window._on_twitch_stdout()
    assert window._account_configured
    assert "secret-text" not in window._twitch_dialog._status_label.text()
    assert (
        "refresh" in window._twitch_dialog._status_label.text().lower()
        or "обнов" in window._twitch_dialog._status_label.text().lower()
    )


def test_missing_credentials_never_starts_twitch(window, monkeypatch):
    from lindoma.core import env

    monkeypatch.setattr(
        env, "resolve_twitch_env", lambda: env.ResolveResult("missing", None, None, None, (), {})
    )
    window.refresh_connection_policy()
    window._channel_edit.setText("test")
    assert not window._start_button.isEnabled()
    window._on_start_stop()
    window.controller.start.assert_not_called()


def test_primary_browser_request_is_allowlisted_and_opened_once(window, fake_qprocess, monkeypatch):
    import json

    from lindoma.core.twitch_pkce import authorize_url

    opened = []
    monkeypatch.setattr(
        simple_mode,
        "QDesktopServices",
        type("Browser", (), {"openUrl": staticmethod(lambda u: opened.append(u) or True)}),
    )
    window._twitch_button.click()
    proc = fake_qprocess.instances[-1]
    url = authorize_url(proc.args[-1], "s" * 43, "v" * 43)
    record = (json.dumps({"type": "browser_authorize", "url": url}) + "\n").encode()
    for _ in range(2):
        proc.stdout = record
        window._on_twitch_stdout()
    assert len(opened) == 1
    assert window._twitch_error_shown
    assert window._channel_edit.placeholderText() == "Канал Twitch"


def test_direct_login_empty_qprocess_eof_does_not_abort(window, fake_qprocess):
    window.start_twitch_login("pkce")
    proc = fake_qprocess.instances[-1]
    proc.read = lambda count: None  # SIP QIODevice at EOF
    window._on_twitch_finished(1, 0)
    assert not window._setup_busy
    assert "1" in window._twitch_dialog._status_label.text()


def test_child_callback_failure_is_contained(window, fake_qprocess):
    window.start_twitch_login("pkce")
    proc = fake_qprocess.instances[-1]

    def broken(count):
        raise RuntimeError("PRIVATE-SENTINEL")

    proc.read = broken
    proc.readyReadStandardOutput.emit()
    assert not window._setup_busy and window._twitch_error_shown
    assert "PRIVATE-SENTINEL" not in window._twitch_dialog._status_label.text()


def test_button_opens_the_setup_dialog(window: SimpleModeWindow) -> None:
    window._twitch_button.click()
    assert window._twitch_dialog.isVisible()
    window._twitch_dialog.hide()


def test_dialog_refuses_a_foreign_activation_address(app: QApplication) -> None:
    dialog = TwitchSetupDialog()
    dialog.show_code("ABC123", "https://twitch.example.com/activate")
    app.processEvents()
    assert "Неподдерживаемый адрес" in dialog._status_label.text()
    assert not dialog._code_label.text()
    assert not dialog._browser_button.isEnabled()
