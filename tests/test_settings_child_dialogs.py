"""Nested Settings prompts leave another active window interactive."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QLineEdit, QMessageBox, QVBoxLayout,
)


@pytest.fixture
def windows():
    app = QApplication.instance() or QApplication([])
    main = QDialog()
    QVBoxLayout(main).addWidget(QLineEdit())
    settings = QDialog()
    layout = QVBoxLayout(settings)
    main.show()
    settings.show()
    app.processEvents()
    yield app, main, settings, layout
    settings.close()
    main.close()


def click(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def assert_main_interactive(main, prompt):
    assert prompt.isVisible()
    assert prompt.windowModality() == Qt.WindowModality.NonModal
    assert QApplication.activeModalWidget() is None
    field = main.findChild(QLineEdit)
    assert main.isEnabled() and field.isEnabled()
    main.activateWindow()
    click(field)
    QTest.keyClicks(field, "test")
    assert field.text().endswith("test")
    assert prompt.isVisible()


def test_diagnostic_file_prompt_is_nonmodal_and_cancel_releases_slot(windows, monkeypatch):
    from lindoma.ui.diagnostics_panel import DiagnosticsPanel
    from lindoma.core import diagnostics

    app, main, settings, layout = windows
    panel = DiagnosticsPanel()
    layout.addWidget(panel)
    export = Mock()
    monkeypatch.setattr(diagnostics, "export_support_log", export)
    app.processEvents()
    click(panel.export)
    dialog = panel._file_dialog
    assert dialog.testOption(QFileDialog.Option.DontUseNativeDialog)
    assert dialog.testOption(QFileDialog.Option.DontConfirmOverwrite)
    panel._choose()
    assert panel._file_dialog is dialog
    assert_main_interactive(main, dialog)
    dialog.reject()
    app.processEvents()
    assert panel._file_dialog is None
    assert panel.export.isEnabled()
    export.assert_not_called()


def test_install_cuda_prompt_rechecks_engine_and_offline_policy(windows, monkeypatch):
    from lindoma.ui import performance_settings as ui
    from lindoma.core import privacy

    app, main, settings, layout = windows
    offline = False
    monkeypatch.setattr(privacy, "offline_enabled", lambda: offline)
    monkeypatch.setattr(ui, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ui, "platform", SimpleNamespace(machine=lambda: "AMD64"))
    monkeypatch.setattr(ui.PerformanceSettingsPanel, "check", lambda self: None)
    panel = ui.PerformanceSettingsPanel()
    layout.addWidget(panel)
    hw = SimpleNamespace(cpu_label="Test", physical=2, logical=4,
                         gpu_label="Test", ram_gib=8, vram_gib=2)
    panel._receive(hw, {"onnx": ("cpu",), "silero": ("cpu",), "silero_cis": ("cpu",)})
    app.processEvents()
    worker = Mock()
    monkeypatch.setattr(ui, "Thread", worker)

    panel.engine.setCurrentIndex(panel.engine.findData("silero"))
    click(panel.accelerator_install)
    dialog = panel._cuda_confirmation
    assert dialog.defaultButton() == dialog.button(QMessageBox.StandardButton.No)
    click(panel.accelerator_install)
    assert panel._cuda_confirmation is dialog
    assert_main_interactive(main, dialog)
    panel.engine.setCurrentIndex(panel.engine.findData("silero_cis"))
    click(dialog.button(QMessageBox.StandardButton.Yes))
    assert panel._cuda_confirmation is None
    worker.assert_not_called()

    click(panel.accelerator_install)
    offline = True
    click(panel._cuda_confirmation.button(QMessageBox.StandardButton.Yes))
    assert panel._cuda_confirmation is None
    worker.assert_not_called()
    assert panel._install_event is None

    offline = False
    click(panel.accelerator_install)
    click(panel._cuda_confirmation.button(QMessageBox.StandardButton.No))
    worker.assert_not_called()
    click(panel.accelerator_install)
    click(panel._cuda_confirmation.button(QMessageBox.StandardButton.Yes))
    worker.assert_called_once()
    assert panel._install_event is not None


def test_ruaccent_prompt_rechecks_frontend_and_offline_policy(windows, monkeypatch):
    from lindoma.ui import accent_settings as ui
    from lindoma.core import privacy

    app, main, settings, layout = windows
    offline = False
    monkeypatch.setattr(privacy, "offline_enabled", lambda: offline)
    monkeypatch.setattr(ui.config, "get_mode", lambda profile: "manual")
    monkeypatch.setattr(ui.config, "get_dictionary", lambda **kwargs: {})
    panel = ui.AccentSettings()
    layout.addWidget(panel)
    # Intercept both local readiness checks and actual installer jobs.
    thread = Mock()
    monkeypatch.setattr(ui, "threading", SimpleNamespace(Thread=thread, Event=ui.threading.Event))
    panel.profile.setCurrentIndex(panel.profile.findData("kokoro_ru"))
    panel.mode.setCurrentIndex(panel.mode.findData("ruaccent"))
    app.processEvents()
    thread.reset_mock()

    click(panel.install)
    dialog = panel._ruaccent_confirmation
    assert dialog.defaultButton() == dialog.button(QMessageBox.StandardButton.No)
    click(panel.install)
    assert panel._ruaccent_confirmation is dialog
    assert_main_interactive(main, dialog)
    panel.mode.setCurrentIndex(panel.mode.findData("manual"))
    click(dialog.button(QMessageBox.StandardButton.Yes))
    thread.assert_not_called()
    assert not panel._busy

    panel.mode.setCurrentIndex(panel.mode.findData("ruaccent"))
    thread.reset_mock()
    click(panel.install)
    offline = True
    click(panel._ruaccent_confirmation.button(QMessageBox.StandardButton.Yes))
    assert panel._ruaccent_confirmation is None
    thread.assert_not_called()
    assert not panel._busy

    offline = False
    click(panel.install)
    click(panel._ruaccent_confirmation.button(QMessageBox.StandardButton.No))
    thread.assert_not_called()
    click(panel.install)
    click(panel._ruaccent_confirmation.button(QMessageBox.StandardButton.Yes))
    thread.assert_called_once()
    assert panel._busy

def test_closing_settings_rejects_pending_child_prompts(monkeypatch):
    from lindoma.ui.appearance import AppearanceDialog
    from lindoma.ui import accent_settings as accent
    from lindoma.ui import performance_settings as perf
    from lindoma.core import privacy, diagnostics

    monkeypatch.setattr(privacy, "offline_enabled", lambda: False)
    monkeypatch.setattr(accent.config, "get_mode", lambda profile: "manual")
    monkeypatch.setattr(perf, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(perf, "platform", SimpleNamespace(machine=lambda: "AMD64"))
    monkeypatch.setattr(perf.PerformanceSettingsPanel, "check", lambda self: None)
    download = Mock()
    monkeypatch.setattr(accent, "threading", SimpleNamespace(Thread=download, Event=accent.threading.Event))
    cuda = Mock()
    monkeypatch.setattr(perf, "Thread", cuda)
    export = Mock()
    monkeypatch.setattr(diagnostics, "export_support_log", export)

    settings = AppearanceDialog()
    settings.show()
    d = settings.diagnostics
    settings.navigate("diagnostics", "checks")
    QApplication.processEvents()
    click(d.export)

    a = settings.accents
    settings.navigate("voice", "pronunciation")
    a.profile.setCurrentIndex(a.profile.findData("kokoro_ru"))
    a.mode.setCurrentIndex(a.mode.findData("ruaccent"))
    download.reset_mock()
    QApplication.processEvents()
    click(a.install)

    p = settings.performance
    settings.navigate("performance", "compute")
    p._receive(None, {"onnx": ("cpu",), "silero": ("cpu",), "silero_cis": ("cpu",)})
    p.engine.setCurrentIndex(p.engine.findData("silero"))
    QApplication.processEvents()
    click(p.accelerator_install)

    assert d._file_dialog.isVisible()
    assert a._ruaccent_confirmation.isVisible()
    assert p._cuda_confirmation.isVisible()
    settings.close()
    QApplication.processEvents()
    assert d._file_dialog is None
    assert a._ruaccent_confirmation is None
    assert p._cuda_confirmation is None
    download.assert_not_called()
    cuda.assert_not_called()
    export.assert_not_called()
