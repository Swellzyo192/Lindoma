"""Embedded cards share one host scroller and persist only their own options."""
from __future__ import annotations

import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFrame, QScrollArea

from lindoma.core.stream_buffer import StreamOptions
from lindoma.plugins.audio import AudioPluginSettings
from lindoma.ui import accent_settings, diagnostics_panel, performance_settings, plugin_settings
from lindoma.ui.preview_controller import preview_controller


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_embedded_panels_have_no_nested_scrolls_and_hardware_check_is_explicit(app, monkeypatch):
    check = Mock()
    monkeypatch.setattr(performance_settings.PerformanceSettingsPanel, "check", check)
    panels = [performance_settings.PerformanceSettingsPanel(embedded=True),
              accent_settings.AccentSettings(embedded=True),
              plugin_settings.PluginSettingsPanel(embedded=True),
              diagnostics_panel.DiagnosticsPanel(embedded=True),
              performance_settings.ChorusSettingsPanel()]
    for panel in panels:
        panel.show()
        app.processEvents()
        assert not panel.findChildren(QScrollArea) and not isinstance(panel, QScrollArea)
        panel.hide()
        panel.show()
    app.processEvents()
    check.assert_not_called()
    QTest.mouseClick(panels[0].probe, Qt.MouseButton.LeftButton)
    assert check.call_count == 1
    for panel in panels:
        panel.close()
    assert "group_duplicates" not in panels[0].flags
    assert not hasattr(panels[1], "mentions") and not hasattr(panels[1], "authors")


def test_performance_and_chorus_saves_do_not_overwrite_other_card_draft_or_keys(app, monkeypatch):
    from lindoma.user_paths import current
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"stream_audio": {
        "depth": 1, "group_duplicates": False, "group_window_s": 3, "future_setting": 12},
        "other": "keep"}), encoding="utf-8")
    monkeypatch.setattr(preview_controller(), "workspace", lambda: None)
    performance = performance_settings.PerformanceSettingsPanel(embedded=True)
    chorus = performance_settings.ChorusSettingsPanel(settings_path=path)
    performance.depth.setValue(2)
    chorus.enabled.setChecked(True)
    chorus.group_window.setValue(5)
    chorus.save.click()
    assert StreamOptions.load().depth == 1
    assert StreamOptions.load().group_duplicates and StreamOptions.load().group_window_s == 5
    performance.save_stream.click()
    assert StreamOptions.load().depth == 2
    assert StreamOptions.load().group_duplicates and StreamOptions.load().group_window_s == 5
    performance.gap.setValue(250)
    performance.save_stream.click()
    chorus.group_window.setValue(4)
    chorus.save.click()
    assert StreamOptions.load().gap_ms == 250
    assert StreamOptions.load().group_window_s == 4
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["stream_audio"]["future_setting"] == 12
    assert data["other"] == "keep"


def test_rvc_external_reload_does_not_destroy_draft(app, monkeypatch):
    initial = AudioPluginSettings(enabled=True, model_id="original")
    latest = [initial]
    monkeypatch.setattr(plugin_settings, "read_plugin_settings", lambda: latest[0])
    save = Mock()
    monkeypatch.setattr(plugin_settings, "save_plugin_settings", save)
    panel = plugin_settings.PluginSettingsPanel(embedded=True)
    panel.model.setText("typed-draft")
    panel.reload()
    assert panel.model.text() == "typed-draft"
    latest[0] = replace(initial, model_id="external")
    panel.reload()
    assert panel.model.text() == "typed-draft"
    assert panel._saved.model_id == "external"
    save.assert_not_called()
    panel.apply.click()
    assert save.call_args.args[0].model_id == "typed-draft"
    latest[0] = replace(initial, model_id="changed-after-save")
    panel.reload()
    assert panel.model.text() == "changed-after-save"


@pytest.mark.parametrize("language", ["ru", "en"])
def test_embedded_cards_fit_narrow_host(language, app, monkeypatch):
    from lindoma.ui import i18n
    monkeypatch.setattr(i18n, "_active", language)
    panels = [performance_settings.PerformanceSettingsPanel(embedded=True),
              accent_settings.AccentSettings(embedded=True),
              plugin_settings.PluginSettingsPanel(embedded=True),
              diagnostics_panel.DiagnosticsPanel(embedded=True),
              performance_settings.ChorusSettingsPanel()]
    panels[2].details.setChecked(True)
    for panel in panels:
        host = QScrollArea()
        host.setWidgetResizable(True)
        host.setWidget(panel)
        host.resize(380, 420)
        host.show()
        app.processEvents()
        assert host.horizontalScrollBar().maximum() == 0, (
            panel.__class__.__name__, language, panel.minimumSizeHint().width(),
            host.viewport().width())
        host.close()
        host.takeWidget()



def test_embedded_performance_and_diagnostics_have_real_card_anchors(app):
    perf = performance_settings.PerformanceSettingsPanel(embedded=True)
    diag = diagnostics_panel.DiagnosticsPanel(embedded=True)
    for panel, cards in (
        (perf, {"compute": perf.probe, "queue": perf.save_stream, "silero": perf.restart}),
        (diag, {"checks": diag.check_button, "report": diag.export}),
    ):
        frames = panel.findChildren(QFrame)
        actual = {frame.objectName(): frame for frame in frames if frame.property("role") == "card"}
        assert set(actual) == {"settings-card-" + key for key in cards}
        for key, control in cards.items():
            assert actual["settings-card-" + key].isAncestorOf(control)


def test_queue_save_invalidates_existing_chorus_generation(app, monkeypatch):
    from types import SimpleNamespace
    from lindoma.user_paths import current
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"stream_audio": {"group_duplicates": True, "group_window_s": 4}}))
    controller = SimpleNamespace(options=StreamOptions.load(), _model_revision=7, invalidate_chorus=Mock())
    monkeypatch.setattr(preview_controller(), "workspace", lambda: SimpleNamespace(controller=controller))
    panel = performance_settings.PerformanceSettingsPanel(embedded=True)
    panel.depth.setValue(2)
    panel.save_stream.click()
    controller.invalidate_chorus.assert_called_once_with()
    assert controller._model_revision == 8
    assert controller.options.group_duplicates and controller.options.group_window_s == 4
