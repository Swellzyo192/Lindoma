"""Twitch prompts must not block the workspace or act on stale consent."""
from unittest.mock import MagicMock, Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QPushButton, QVBoxLayout

from lindoma.core import env
from lindoma.ui import simple_mode


@pytest.fixture
def workspace(monkeypatch):
    app = QApplication.instance() or QApplication([])
    from lindoma.core import audio_devices
    monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda *a, **k: [])
    account = env.ResolveResult("primary", None, "public", "test-token", (), {})
    monkeypatch.setattr(env, "resolve_twitch_env", lambda: env.ResolveResult(
        account.source, account.path, account.client_id, account.token, (), {}))
    monkeypatch.setattr("lindoma.core.privacy.offline_enabled", lambda: False)
    process = Mock()
    monkeypatch.setattr(simple_mode, "QProcess", process)
    window = simple_mode.SimpleModeWindow(MagicMock())
    settings = QDialog()
    QVBoxLayout(settings).addWidget(window.account_tools)
    window.show()
    settings.show()
    app.processEvents()
    yield window, settings, process, account
    window.close()
    settings.close()
    app.processEvents()


def _assert_modeless_and_input(window, dialog):
    assert dialog.isVisible()
    assert dialog.parentWidget() is window.account_tools
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    assert QApplication.activeModalWidget() is None
    window._channel_edit.setFocus()
    QTest.keyClicks(window._channel_edit, "stream")
    assert "stream" in window._channel_edit.text()


def test_logout_prompt_preserves_workspace_and_cancel(workspace):
    window, settings, process, account = workspace
    QTest.mouseClick(window._forget_account, Qt.MouseButton.LeftButton)
    prompt = window._account_prompt
    assert isinstance(prompt, QMessageBox)
    _assert_modeless_and_input(window, prompt)
    QTest.mouseClick(window._forget_account, Qt.MouseButton.LeftButton)
    assert window._account_prompt is prompt
    assert prompt.defaultButton() is prompt.button(QMessageBox.StandardButton.No)
    QTest.mouseClick(prompt.button(QMessageBox.StandardButton.No), Qt.MouseButton.LeftButton)
    assert window._account_prompt is None
    process.assert_not_called()


def test_logout_rechecks_running_session_and_account(workspace, monkeypatch):
    window, settings, process, account = workspace
    window._account_operation("logout")
    prompt = window._account_prompt
    window._running = True
    QTest.mouseClick(prompt.button(QMessageBox.StandardButton.Yes), Qt.MouseButton.LeftButton)
    process.assert_not_called()
    window._running = False
    window._account_operation("logout")
    prompt = window._account_prompt
    account.token = "different-token"
    QTest.mouseClick(prompt.button(QMessageBox.StandardButton.Yes), Qt.MouseButton.LeftButton)
    process.assert_not_called()


def test_advanced_client_id_draft_preserved_and_offline_rechecked(workspace, monkeypatch):
    window, settings, process, account = workspace
    window._on_configure_twitch(force_client=True)
    prompt = window._account_prompt
    _assert_modeless_and_input(window, prompt)
    field = next(field for field in prompt.findChildren(QLineEdit)
                 if field.accessibleName() == "Twitch Client ID")
    field.selectAll()
    QTest.keyClicks(field, "new-public")
    window._on_configure_twitch(force_client=True)
    assert window._account_prompt is prompt and field.text() == "new-public"
    monkeypatch.setattr("lindoma.core.privacy.offline_enabled", lambda: True)
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert window._account_prompt is None
    process.assert_not_called()


def test_authorization_progress_modeless(workspace):
    window, settings, process, account = workspace
    window._on_configure_twitch(force_client=True)
    prompt = window._account_prompt
    field = next(field for field in prompt.findChildren(QLineEdit)
                 if field.accessibleName() == "Twitch Client ID")
    field.setText("public-app")
    proceed = next(button for button in prompt.findChildren(QPushButton) if button.isDefault())
    QTest.mouseClick(proceed, Qt.MouseButton.LeftButton)
    assert window._account_prompt is None and process.call_count == 1
    assert window._setup_busy
    assert not window._twitch_dialog.isModal()
    assert QApplication.activeModalWidget() is None
    window._twitch_dialog.reject()
    assert not window._setup_busy


def test_confirmed_logout_and_owner_shutdown(workspace):
    window, settings, process, account = workspace
    window._account_operation("logout")
    prompt = window._account_prompt
    QTest.mouseClick(prompt.button(QMessageBox.StandardButton.Yes), Qt.MouseButton.LeftButton)
    assert window._account_prompt is None
    assert process.call_count == 1
    assert process.return_value.setArguments.call_args.args[0][-2:] == ["--action", "logout"]
    window._twitch_dialog.reject()
    window._account_operation("logout")
    prompt = window._account_prompt
    assert prompt.isVisible()
    window.close()
    assert window._account_prompt is None and not prompt.isVisible()
    assert process.call_count == 1
