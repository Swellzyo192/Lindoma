"""Desktop Settings and the stream workspace remain independently usable."""
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox

from lindoma.core.runtime import SimpleModeController, VoiceOption
from lindoma.ui.main_window import MainWindow
from lindoma.ui.voice_catalog import VoiceCatalogWindow


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    registry = Mock(languages=[], available_sources=[])
    registry.filter_voices.return_value = []
    voice = VoiceOption("silero_ru_baya", "Baya", "silero")
    monkeypatch.setattr(SimpleModeController, "list_voices", lambda _: [voice])
    monkeypatch.setattr(SimpleModeController, "warm_voice", lambda *a: None)
    monkeypatch.setattr("lindoma.ui.main_window.VoiceCatalogWindow",
                        lambda parent: VoiceCatalogWindow(parent=parent, entries=[]))
    window = MainWindow(registry, settings_path=tmp_path / "settings.json")
    window.show()
    QApplication.processEvents()
    yield window
    window.close()


def click(widget):
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def tab(window, index):
    bar = window.tabs.tabBar()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
    QApplication.processEvents()
    assert window.tabs.currentIndex() == index


@pytest.mark.parametrize("with_settings", [False, True])
def test_same_workspace_actions_with_and_without_settings(desktop, with_settings):
    w = desktop
    if with_settings:
        click(w.settings_button)
        d = w._appearance_window
        d.navigate("chat", "filters")
        QTest.keyClicks(d.filters.words, "unsaved draft")
        assert QApplication.activeModalWidget() is None
    w.activateWindow()
    s = w._simple_window
    click(s._channel_edit)
    QTest.keyClicks(s._channel_edit, "sandbox_room")
    assert s._channel_edit.text() == "sandbox_room"
    click(s.catalog)
    assert w.tabs.currentWidget() is w.catalog_page
    QTest.keyClicks(w._catalog_window._search, "offline")
    assert w._catalog_window._search.text() == "offline"
    tab(w, 1)
    QTest.keyClicks(w.manual_chat.input, "manual draft")
    assert w.manual_chat.input.text() == "manual draft"
    tab(w, 2)
    QTest.keyClicks(w.voice_picker._search_edit, "baya")
    assert w.voice_picker._search_edit.text() == "baya"
    w._simple_window.controller._played_history.append(
        SimpleNamespace(message_id="done", completed_at=1_700_000_000, platform="twitch",
                        user="viewer", message="Sample"))
    tab(w, 4)
    assert w.spoken_history.items.count() == 1
    click(w.spoken_history.clear)
    assert w.spoken_history.items.count() == 0
    tab(w, 0)
    assert s._channel_edit.text() == "sandbox_room"
    if with_settings:
        assert d.isVisible()
        click(w.settings_button)
        assert w._appearance_window is d and d.filters.words.toPlainText() == "unsaved draft"
        assert d.category == "chat"


def test_settings_does_not_cancel_test_chat_preparation_or_force_parent_z_order(desktop):
    w = desktop
    tab(w, 1)
    with patch.object(w.manual_chat, "cancel_prepare", wraps=w.manual_chat.cancel_prepare) as cancel:
        click(w.settings_button)
        d = w._appearance_window
        assert not d.isModal()
        assert not d.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        assert d.windowHandle().transientParent() is None
        cancel.assert_not_called()
        d.showMinimized()
        click(w.settings_button)
        assert d.isVisible() and not d.isMinimized()
        w.close()
        QApplication.processEvents()
        assert not d.isVisible()


@pytest.mark.parametrize("export_in_progress", [False, True])
def test_foreground_settings_does_not_intercept_live_queue_or_stop(desktop, tmp_path, export_in_progress):
    w = desktop
    s, panel = w._simple_window, w.queue_panel
    items = [SimpleNamespace(message_id=mid, user="viewer", message=mid, platform="twitch",
                             is_mod=False, is_vip=False, is_subscriber=False) for mid in ("a", "b")]
    stream = Mock(running=True, paused=False, active_message_id="a", inflight_message=items[0],
                  pending_messages=items[:], volume=.0001, drop_counts={}, played_history=[])
    stream.pause.side_effect = lambda: setattr(stream, "paused", True)
    stream.resume.side_effect = lambda: setattr(stream, "paused", False)
    stream.clear.side_effect = lambda: setattr(stream, "pending_messages", [])
    stream.skip_current.side_effect = lambda mid: mid == stream.active_message_id
    stream.stop.side_effect = lambda **kw: setattr(stream, "running", False)
    entered, release = Event(), Event()

    def export(*args):
        entered.set()
        release.wait(5)
        return {"log_status": "no_logs", "records": 0}

    with patch.object(s, "_controller", stream), patch("lindoma.core.diagnostics.export_support_log", export):
        s._running = True
        panel.set_controller(stream)
        panel.set_controls_enabled(True)
        s._start_button.setEnabled(True)
        click(w.settings_button)
        d = w._appearance_window
        if export_in_progress:
            d.navigate("diagnostics", "checks")
            report = d.diagnostics
            click(report.export)
            picker = report._file_dialog
            assert picker.isVisible() and QApplication.activeModalWidget() is None
            picker.selectFile(str(tmp_path / "diagnostic.jsonl"))
            save = picker.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
            click(save)
            assert entered.wait(1) and not report.export.isEnabled()
        else:
            d.navigate("chat", "filters")
        stream.pause.assert_not_called()
        stream.clear.assert_not_called()
        stream.stop.assert_not_called()
        try:
            for ctrl in (panel.pause_btn, panel.pause_btn, panel.skip_btn, panel.clear_btn, s._start_button):
                click(ctrl)
        finally:
            release.set()
        stream.pause.assert_called_once_with()
        stream.resume.assert_called_once_with()
        stream.skip_current.assert_called_once_with("a")
        stream.clear.assert_called_once_with()
        stream.stop.assert_called_once_with(timeout=0)
        assert not s._running and w._appearance_window.isVisible()
