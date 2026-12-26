"""Offline moderation regressions: send via the actual Qt controls, never a service."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from lindoma.core import filter_presets
from lindoma.core.message_filters import FilterSettings, save_filter_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.tts.silero_engine import SileroEngine
from lindoma.ui.manual_chat import ManualChat
from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel

MARK = "тестовыйзапрет"
SIGNAL = "слово скрыто"
SILERO = "silero_ru_baya"


@pytest.fixture
def form(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    registry = Mock()
    chat = ManualChat(registry, settings_path=path)
    voices = [SimpleNamespace(id=id_, name=id_, language="ru", source=engine, is_local=engine != "edge")
              for id_, engine in ((SILERO, "silero"), ("local", "piper"), ("kokoro", "kokoro"), ("cloud", "edge"))]
    chat._receive_scan(voices, [])
    monkeypatch.setattr("lindoma.ui.manual_chat._metric", Mock())
    monkeypatch.setattr("lindoma.ui.manual_chat.process_audio", lambda audio, **_: audio)
    monkeypatch.setattr(chat.output, "play", Mock())
    monkeypatch.setattr("lindoma.core.privacy.offline_enabled", lambda: False)
    yield chat, registry, path
    chat.close()


def enter(chat, text, voice):
    chat.select_voice(voice)
    if voice == "cloud":
        chat.cloud_ok.setChecked(True)
    chat.input.setText(text)
    assert chat.send.isEnabled()
    QTest.mouseClick(chat.send, Qt.MouseButton.LeftButton)


def finish(chat):
    for _ in range(250):
        if chat.job.cancel_event is None:
            return
        QTest.qWait(8)
    pytest.fail("Test speech did not finish")


@pytest.mark.parametrize("voice", ["local", "cloud", "kokoro", SILERO])
def test_block_and_saved_replacement_before_engine_or_cloud(form, voice):
    chat, registry, path = form
    # Save via the actual Settings panel while Test Chat is already open.
    panel = ChatFilterSettingsPanel(settings_path=path)
    panel.words.setPlainText(MARK)
    panel.stream_limit.setValue(3)
    panel.save.click()
    raw = "привет " + MARK
    enter(chat, raw, voice)
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == raw and not chat.history.toPlainText()
    assert "фильтр" in chat.status.text().lower()
    panel.swears.setCurrentIndex(panel.swears.findData("replace"))
    panel.replacement.setText(SIGNAL)
    panel.save.click()
    panel.close()
    enter(chat, raw, voice)
    finish(chat)
    sent = registry._get_engine.return_value.speak.call_args
    assert sent.args[0] == "привет " + SIGNAL
    assert MARK not in str(sent) and MARK not in chat.history.toPlainText()
    assert SIGNAL in chat.history.toPlainText() and "замен" in chat.status.text().lower()


def test_expanded_silero_numbers_and_retry_checked(form):
    chat, registry, path = form
    registry._get_engine.return_value = Mock(spec=SileroEngine)
    save_filter_settings(FilterSettings(swear_words=["сорок два", "не-надо"]), path)
    enter(chat, "42", SILERO)
    finish(chat)
    registry._get_engine.assert_not_called()
    enter(chat, "не‑надо", SILERO)  # safe primary; normal hyphen alternative is not safe
    finish(chat)
    sent = registry._get_engine.return_value.speak.call_args
    assert sent.args[0] == "не‑надо" and not sent.kwargs.get("allow_typographic_retry")
    enter(chat, "ну‑ка", SILERO)
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.kwargs["allow_typographic_retry"] is True



def test_unreadable_profile_is_not_permission_to_send(form):
    chat, registry, path = form
    path.write_text("{", encoding="utf-8")
    enter(chat, MARK, "cloud")
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == MARK and not chat.history.toPlainText()


@pytest.mark.parametrize("platform,other", [("twitch", "youtube"), ("youtube", "twitch")])
def test_active_presets_in_manual_and_platform_scoped_in_live(form, platform, other):
    chat, registry, path = form
    key = platform + "_insults"
    policy = FilterSettings(preset_ids=[key], cooldown_seconds=300)
    fake = replace(filter_presets._BY_ID[key], terms=(MARK,))
    filter_presets._terms.cache_clear()
    try:
        with patch.dict(filter_presets._BY_ID, {key: fake}):
            save_filter_settings(policy, path)
            enter(chat, MARK, "cloud")
            finish(chat)
            registry._get_engine.assert_not_called()
            for source in (platform, other):
                ctrl = SimpleModeController(platform=source, filter_settings=policy)
                ctrl._log = Mock()
                queue = asyncio.Queue()
                ctrl._make_handler(queue)(SimpleNamespace(message=MARK, user="fixture"))
                assert queue.empty() == (source == platform)
            save_filter_settings(replace(policy, preset_ids=[]), path)
            for _ in range(2):
                enter(chat, MARK, "cloud")
                finish(chat)
            assert registry._get_engine.return_value.speak.call_count == 2  # no viewer cooldown
    finally:
        filter_presets._terms.cache_clear()
