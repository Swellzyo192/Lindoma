"""The stream focus toggle applies a persisted snapshot, never an unsaved draft."""

from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from lindoma.core import focus_mode
from lindoma.core.runtime import SimpleModeController, VoiceOption
from lindoma.ui.focus_settings import FocusSettingsPanel
from lindoma.ui.simple_mode import SimpleModeWindow


def click(widget):
    QApplication.processEvents()
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(8, widget.height() // 2))
    QApplication.processEvents()


def test_focus_settings_saved_toggle_does_not_apply_draft(tmp_path):
    path = tmp_path / "settings.json"
    panel = FocusSettingsPanel("twitch", settings_path=path)
    changed = Mock()
    panel.changed.connect(changed)
    panel.show()
    assert not panel.toggle.isChecked() and not panel.toggle.isEnabled()
    assert not panel.editor.isVisible()
    assert panel.availability.text()

    click(panel.configure)
    QTest.keyClicks(panel.twitch, "@Streamer, @ALT")
    assert not panel.toggle.isEnabled()
    click(panel.save)
    assert panel.toggle.isEnabled() and not panel.toggle.isChecked()
    saved = focus_mode.load(path)
    assert saved.twitch_aliases and saved == panel.settings
    changed.assert_called_once_with(saved)

    panel.twitch.setText("@unsaved")
    click(panel.configure)
    assert not panel.editor.isVisible()
    click(panel.configure)
    assert panel.editor.isVisible() and panel.twitch.text() == "@unsaved"
    click(panel.toggle)
    assert panel.toggle.isChecked()
    assert focus_mode.load(path).twitch_aliases == saved.twitch_aliases
    assert changed.call_args.args[0].enabled
    assert changed.call_args.args[0].twitch_aliases == saved.twitch_aliases
    assert panel.twitch.text() == "@unsaved"

    click(panel.save)
    updated = focus_mode.load(path)
    assert updated.twitch_aliases == ("unsaved",) and updated.enabled
    panel.set_platform("youtube")
    assert not panel.toggle.isChecked() and not panel.toggle.isEnabled()
    assert focus_mode.load(path).enabled
    assert panel.availability.text()
    panel.set_platform("twitch")
    assert panel.toggle.isChecked() and panel.toggle.isEnabled()

    panel.twitch.clear()
    click(panel.save)
    assert not panel.toggle.isChecked() and not panel.toggle.isEnabled()
    assert not focus_mode.load(path).enabled
    panel.close()


def test_focus_settings_errors_do_not_overwrite_or_apply(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    focus_mode.save(focus_mode.FocusSettings(twitch_aliases=("valid",)), path)
    panel = FocusSettingsPanel("twitch", settings_path=path)
    changed = Mock()
    panel.changed.connect(changed)
    panel.show()
    click(panel.configure)
    original = path.read_bytes()
    for invalid in ("@bad!", ", ".join(f"user{i}" for i in range(9))):
        panel.twitch.setText(invalid)
        click(panel.save)
        assert panel.feedback.text()
        assert path.read_bytes() == original
        changed.assert_not_called()

    def failed(*_):
        raise OSError("test write failure")

    monkeypatch.setattr(focus_mode, "save", failed)
    click(panel.toggle)
    assert not panel.toggle.isChecked()
    assert panel.twitch.text() == ", ".join(f"user{i}" for i in range(9))
    changed.assert_not_called()
    assert path.read_bytes() == original
    panel.close()


def test_focus_controls_remain_available_during_stream(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    saved = focus_mode.save(focus_mode.FocusSettings(twitch_aliases=("streamer",)), path)
    monkeypatch.setattr(SimpleModeController, "list_voices",
                        lambda _: [VoiceOption("silero_ru_baya", "Baya", "silero")])
    monkeypatch.setattr(SimpleModeController, "warm_voice", lambda *_: None)
    window = SimpleModeWindow(settings_path=path)
    window.resize(480, 460)
    window.show()
    stream = window.controller
    panel = window.focus_settings
    assert stream._focus_snapshot == saved
    focus = Mock()
    panel.changed.connect(focus)
    window._running = True
    window._sync_controls()
    try:
        assert panel.toggle.isEnabled()
        assert not window._platform_combo.isEnabled()
        click(panel.toggle)
        assert focus.call_args.args[0].enabled
        assert focus.call_args.args[0].twitch_aliases == saved.twitch_aliases
        assert stream._focus_snapshot == focus.call_args.args[0]
        click(panel.configure)
        panel.prefixes.setText("Question")
        click(panel.save)
        assert focus.call_args.args[0].prefixes
        assert stream._focus_snapshot == focus.call_args.args[0]
        assert window._running
        assert window._start_button.isVisible()
        assert window._setup_scroll.horizontalScrollBar().maximum() == 0
        assert QApplication.activeModalWidget() is None
        assert focus_mode.load(path) == panel.settings
    finally:
        window._running = False
        window.close()


@pytest.mark.parametrize("locale", ["ru", "en"])
def test_focus_panel_localized_status_and_compact_editor(tmp_path, monkeypatch, locale):
    from lindoma.ui import i18n

    monkeypatch.setattr(i18n, "_active", locale)
    panel = FocusSettingsPanel("youtube", settings_path=tmp_path / "settings.json")
    panel.resize(320, 300)
    panel.show()
    assert panel.toggle.text()
    assert "YouTube" in panel.availability.text()
    click(panel.configure)
    QApplication.processEvents()
    assert panel.minimumSizeHint().width() <= 320
    panel.close()
