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


@pytest.mark.parametrize("voice", ["cloud", SILERO])
def test_bad_policy_is_not_an_empty_policy(form, voice):
    import json
    from PyQt6.QtWidgets import QPushButton

    chat, registry, path = form
    path.write_text(json.dumps({"filters": {"swear_words": MARK}}), encoding="utf-8")
    original = path.read_bytes()
    # Do not let the settings editor wipe a profile it could not interpret.
    panel = ChatFilterSettingsPanel(settings_path=path)
    assert not hasattr(panel, "save")
    assert "settings.json" in panel.status.text()
    enter(chat, MARK, voice)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == MARK and not chat.history.toPlainText()
    assert path.read_bytes() == original
    # After an external repair the same panel and the same draft work again.
    path.write_text(json.dumps({"filters": {"swear_words": [MARK]}}), encoding="utf-8")
    panel.findChild(QPushButton, "filterPolicyReload").click()
    assert panel.words.toPlainText() == MARK
    enter(chat, MARK, voice)
    registry._get_engine.assert_not_called()
    panel.close()


@pytest.mark.parametrize("platform,target", [("twitch", "fixture"), ("youtube", "abcdefghijk")])
def test_bad_live_policy_stops_before_listener_or_engine(form, monkeypatch, platform, target):
    import json
    from lindoma.core import message_filters
    from lindoma.core.message_filters import FilterPolicyError

    _, _, path = form
    monkeypatch.setattr(message_filters, "SETTINGS_PATH", path)
    path.write_text(json.dumps({"filters": {"preset_ids": ["unknown"]}}), encoding="utf-8")
    listen = Mock()
    ctrl = SimpleModeController(platform=platform, listener_factory=listen)
    assert ctrl._filter.check("u", MARK, platform=platform).action == "skip"
    engine = Mock()
    monkeypatch.setattr("lindoma.core.runtime._default_engine", engine)
    with pytest.raises(FilterPolicyError):
        ctrl.start(target)
    listen.assert_not_called()
    engine.assert_not_called()
    assert not ctrl.running


def test_editor_does_not_replace_an_invalid_policy_changed_on_disk(form):
    import json
    _, _, path = form
    panel = ChatFilterSettingsPanel(settings_path=path)
    panel.words.setPlainText(MARK)
    path.write_text(json.dumps({"filters": {"preset_ids": ["unknown"]}}), encoding="utf-8")
    original = path.read_bytes()
    panel.save.click()
    assert path.read_bytes() == original and "settings.json" in panel.status.text()
    panel.close()


def test_legacy_filter_in_real_editor_blocks_the_last_rule(form):
    import json
    chat, registry, path = form
    last = "z" * 100
    words = [f"entry{i:04d}" for i in range(999)] + [last]
    path.write_text(json.dumps({"filters": {"swear_words": words}}), encoding="utf-8")
    panel = ChatFilterSettingsPanel(settings_path=path)
    assert panel.words.toPlainText().splitlines() == words
    panel.save.click()
    assert json.loads(path.read_text(encoding="utf-8"))["filters"]["swear_words"] == words
    enter(chat, last, "cloud")
    registry._get_engine.assert_not_called()
    assert not chat.history.toPlainText()
    panel.close()


@pytest.mark.parametrize("voice,source", [("kokoro_ru_sveta", "kokoro"), ("silero_cis_ru_aigul", "silero"), (SILERO, "silero")])
def test_marked_cyrillic_word_is_filtered_in_actual_test_chat(form, voice, source):
    chat, registry, path = form
    chat._receive_scan([SimpleNamespace(id=voice, name=voice, language="ru", source=source, is_local=True)], [])
    raw = "до пров+ерка, сл+ово!"
    panel = ChatFilterSettingsPanel(settings_path=path)
    panel.words.setPlainText("проверка")
    panel.save.click()
    enter(chat, raw, voice)
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == raw and not chat.history.toPlainText()
    panel.swears.setCurrentIndex(panel.swears.findData("replace"))
    panel.replacement.setText("скрыто")
    panel.save.click()
    panel.close()
    enter(chat, raw, voice)
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.args[0] == "до скрыто, сл+ово!"
    assert "пров+ерка" not in chat.history.toPlainText()


@pytest.mark.parametrize("voice", ["local", "cloud", SILERO])
def test_saved_disguise_option_reaches_manual_chat(form, voice):
    chat, registry, path = form
    panel = ChatFilterSettingsPanel(settings_path=path)
    assert not panel.disguised_words.isChecked()
    panel.words.setPlainText("маяк")
    panel.disguised_words.setChecked(True)
    panel.save.click()
    from lindoma.core.message_filters import load_filter_settings
    assert load_filter_settings(path, strict=True).match_disguised_words
    raw = "до м.а.я.к после"
    enter(chat, raw, voice)
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == raw and not chat.history.toPlainText()
    panel.swears.setCurrentIndex(panel.swears.findData("replace"))
    panel.replacement.setText("скрыто")
    panel.save.click()
    restored = ChatFilterSettingsPanel(settings_path=path)
    assert restored.disguised_words.isChecked()
    restored.close()
    panel.close()
    enter(chat, raw, voice)
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.args[0] == "до скрыто после"
    assert "м.а.я.к" not in chat.history.toPlainText()


@pytest.mark.parametrize("voice", ["local", "kokoro", "cloud", SILERO])
@pytest.mark.parametrize("address", ["viewer@example.com", "viewer+tag@example.test"])
def test_email_not_sent_to_engine_or_in_history(form, voice, address):
    chat, registry, path = form
    text = f"до ({address}), после"
    save_filter_settings(FilterSettings(link_mode="skip"), path)
    enter(chat, text, voice)
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == text and not chat.history.toPlainText()
    save_filter_settings(FilterSettings(link_mode="replace"), path)
    enter(chat, text, voice)
    finish(chat)
    sent = registry._get_engine.return_value.speak.call_args
    assert sent.args[0] == "до (ссылка), после"
    assert address not in chat.history.toPlainText() and "viewer" not in chat.history.toPlainText()
