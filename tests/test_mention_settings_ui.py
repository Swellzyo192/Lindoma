"""Mention settings are edited and saved through real Qt controls."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
pytest.importorskip("PyQt6")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from lindoma.core import mention_speech
from lindoma.core.message_filters import FilterSettings, save_filter_settings
from lindoma.ui.appearance import AppearanceDialog
from lindoma.ui.manual_chat import ManualChat
from lindoma.ui.mention_settings import MentionSpeechSettings


def click(widget):
    assert widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def select(panel, key):
    panel.mode.setCurrentIndex(panel.mode.findData(key))
    QApplication.processEvents()


def test_mention_modes_preview_draft_and_save(tmp_path):
    path = tmp_path / "settings.json"
    dialog = AppearanceDialog(settings_path=path)
    dialog.navigate("voice", "mentions")
    panel = dialog._mentions_page.ensure_built()
    assert dialog.active_scroll.widget().isAncestorOf(panel)
    dialog.show()
    QApplication.processEvents()
    assert panel.mode.currentData() == "for"
    assert panel.prefix.isHidden()
    assert "Для" in panel.preview.text() and "For " in panel.preview.text()
    assert panel.mode.count() == 5

    for mode in ("addressed", "name", "legacy"):
        select(panel, mode)
        assert panel.prefix.isHidden()
        assert panel.preview.text().startswith("RU:")
        assert mention_speech.load(path).mode == "for"  # unsaved choice
    select(panel, "custom")
    assert panel.prefix.isVisible()
    assert not panel.save.isEnabled()
    QTest.keyClicks(panel.prefix, "Attention")
    assert panel.save.isEnabled()
    assert "Attention" in panel.preview.text()
    select(panel, "name")
    select(panel, "custom")
    assert panel.prefix.text() == "Attention"
    click(panel.save)
    assert mention_speech.load(path) == mention_speech.MentionSettings(mode="custom", prefix="Attention")

    reopened = MentionSpeechSettings(settings_path=path)
    reopened.show()
    assert reopened.mode.currentData() == "custom"
    assert reopened.prefix.text() == "Attention"
    reopened.prefix.setText("viewer@example.test")
    assert not reopened.save.isEnabled()
    assert mention_speech.load(path).prefix == "Attention"
    reopened.close()
    dialog.close()


def test_custom_prefix_obeys_saved_filters(tmp_path):
    path = tmp_path / "settings.json"
    save_filter_settings(FilterSettings(swear_words=["marker"]), path)
    panel = MentionSpeechSettings(settings_path=path)
    panel.show()
    select(panel, "custom")
    panel.prefix.setText("marker")
    if panel.save.isEnabled():
        click(panel.save)
    assert mention_speech.load(path).mode == "for"
    panel.close()


@pytest.mark.parametrize("russian,expected", [(True, "Для Alex"), (False, "For Alex")])
def test_test_chat_picks_saved_mention_preferences_immediately(tmp_path, monkeypatch, russian, expected):
    path = tmp_path / "settings.json"
    registry = Mock()
    chat = ManualChat(registry, settings_path=path)
    voice = SimpleNamespace(id="local", name="Local", language="ru" if russian else "en", source="piper", is_local=True)
    chat._receive_scan([voice], [])
    chat.select_voice("local")
    monkeypatch.setattr("lindoma.ui.manual_chat.process_audio", lambda audio, **_: audio)
    monkeypatch.setattr("lindoma.ui.manual_chat._metric", Mock())
    monkeypatch.setattr(chat.output, "play", Mock())
    chat.show()
    panel = MentionSpeechSettings(settings_path=path)
    panel.show()

    def enter(text):
        chat.input.setText(text)
        click(chat.send)
        for _ in range(250):
            if chat.job.cancel_event is None:
                return
            QTest.qWait(8)
        pytest.fail("Test speech did not finish")

    enter("@Alex hello!")
    spoke = registry._get_engine.return_value.speak
    assert spoke.call_args.args[0].startswith(expected)
    assert "@Alex hello!" in chat.history.toPlainText()
    assert expected not in chat.history.toPlainText()
    select(panel, "name")
    enter("@Alex hello!")
    assert spoke.call_args.args[0].startswith(expected)  # editing is not applying
    click(panel.save)
    enter("@Alex hello!")
    assert spoke.call_args.args[0].startswith("Alex")
    assert not spoke.call_args.args[0].startswith(expected)
    assert chat.history.toPlainText().count("@Alex hello!") == 3
    chat.close()
    panel.close()


@pytest.mark.parametrize("locale,first", [("ru", "Для [ник]"), ("en", "For [nickname]")])
def test_compact_selector_is_localized(tmp_path, monkeypatch, locale, first):
    from lindoma.ui import i18n

    monkeypatch.setattr(i18n, "_active", locale)
    panel = MentionSpeechSettings(settings_path=tmp_path / "settings.json")
    panel.show()
    assert panel.mode.itemText(0) == first
    assert panel.prefix.maxLength() == mention_speech.MAX_PREFIX
    assert "RU: Для Alex" in panel.preview.text()
    assert "EN: For Alex" in panel.preview.text()
    select(panel, "custom")
    assert panel.prefix.isVisible()
    panel.close()
