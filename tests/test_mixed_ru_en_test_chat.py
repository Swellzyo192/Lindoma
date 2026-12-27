"""Exercise the actual Test Chat composer, job, moderation and resource contract."""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from lindoma.core.message_filters import FilterSettings, save_filter_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.tts import mixed_ru_en
from lindoma.tts.silero_engine import SileroEngine
from lindoma.ui.manual_chat import ManualChat

VOICE = "silero_ru_baya"
OTHER = "silero_cis_ru_aigul"
KEY = "test_mixed_ru_en"


@pytest.fixture
def form(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    registry = Mock()
    chat = ManualChat(registry, settings_path=path)
    voices = [SimpleNamespace(id=voice, name=voice, language="ru", source="silero", is_local=True)
              for voice in sorted(mixed_ru_en.VOICES | {OTHER, "silero_custom_baya"})]
    voices.extend(SimpleNamespace(id=voice, name=voice, language="en", source=source,
                                  is_local=source != "edge")
                  for voice, source in (("piper", "piper"), ("edge", "edge"), ("kokoro", "kokoro")))
    chat._receive_scan(voices, [])
    chat.show()
    chat.select_voice(VOICE)
    monkeypatch.setattr("lindoma.ui.manual_chat._metric", Mock())
    monkeypatch.setattr("lindoma.ui.manual_chat.process_audio", lambda audio, **_: audio)
    monkeypatch.setattr(chat.output, "play", Mock())
    monkeypatch.setattr("lindoma.core.privacy.offline_enabled", lambda: False)
    yield chat, registry, path
    chat.stop()
    finish(chat)
    chat.close()


def finish(chat):
    for _ in range(400):
        if chat.job.cancel_event is None:
            return
        QTest.qWait(5)
    pytest.fail("Test speech did not finish")


def submit(chat, text, voice=VOICE):
    chat.select_voice(voice)
    if voice == "edge":
        chat.cloud_ok.setChecked(True)
    chat.input.setText(text)
    assert chat.send.isEnabled()
    QTest.mouseClick(chat.send, Qt.MouseButton.LeftButton)


def enable(chat):
    assert chat.mixed_ok.isVisible() and chat.mixed_ok.isEnabled()
    QTest.mouseClick(chat.mixed_ok, Qt.MouseButton.LeftButton)
    assert chat.mixed_ok.isChecked()


def test_default_off_persist_and_exact_voice_scope(form):
    chat, registry, path = form
    assert not chat.mixed_ok.isChecked() and not path.exists()
    update_settings(path, lambda data: data.update({"keep": "fixture"}))
    enable(chat)
    assert read_settings(path) == {"keep": "fixture", KEY: True}
    for voice in mixed_ru_en.VOICES:
        chat.select_voice(voice)
        assert chat.mixed_ok.isVisible() and chat.mixed_ok.isChecked()
    for voice in (OTHER, "silero_custom_baya", "piper", "edge", "kokoro"):
        chat.select_voice(voice)
        assert chat.mixed_ok.isHidden()
    reopened = ManualChat(registry, settings_path=path)
    assert reopened.mixed_ok.isChecked()
    reopened.close()
    chat.select_voice(VOICE)
    QTest.mouseClick(chat.mixed_ok, Qt.MouseButton.LeftButton)
    assert read_settings(path) == {"keep": "fixture", KEY: False}


def test_disabled_and_non_target_paths_do_not_load_lexicon(form, monkeypatch):
    chat, registry, path = form
    load = Mock(side_effect=AssertionError("disabled frontend loaded"))
    monkeypatch.setattr(mixed_ru_en, "load_lexicon", load)
    submit(chat, "привет game")
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.args[:2] == ("привет game", VOICE)
    enable(chat)
    for voice in ("piper", "edge", "kokoro", OTHER):
        submit(chat, "hello", voice)
        finish(chat)
        assert registry._get_engine.return_value.speak.call_args.args[:2] == ("hello", voice)
    load.assert_not_called()


@pytest.mark.parametrize("voice", sorted(mixed_ru_en.VOICES))
def test_all_target_voices_dispatch_same_selected_voice_and_keep_source_history(form, voice):
    chat, registry, _ = form
    enable(chat)
    submit(chat, "го next game, 120 FPS", voice)
    finish(chat)
    call = registry._get_engine.return_value.speak.call_args
    assert call.args[1] == voice
    assert "некст гейм" in call.args[0] and "сто двадцать эф пи эс" in call.args[0]
    assert not any(c.isascii() and c.isalpha() for c in call.args[0])
    assert "го next game, 120 FPS" in chat.history.toPlainText()
    assert chat.input.text() == ""


def test_dictionary_loaded_off_gui_thread(form, monkeypatch):
    chat, registry, _ = form
    enable(chat)
    gui = threading.get_ident()
    threads: list[int] = []
    lex = mixed_ru_en.Lexicon()

    def load():
        threads.append(threading.get_ident())
        return lex

    monkeypatch.setattr(mixed_ru_en, "load_lexicon", load)
    submit(chat, "hello")
    finish(chat)
    assert len(threads) == 1 and threads[0] != gui
    assert registry._get_engine.return_value.speak.call_args.args[0] == "хэлоу"


@pytest.mark.parametrize("word", ["game", "гейм", "двадцать", "кью"])
def test_original_phonetic_numeric_and_unknown_moderation(form, word):
    chat, registry, path = form
    enable(chat)
    save_filter_settings(FilterSettings(swear_words=[word]), path)
    raw = {"game": "привет game", "гейм": "привет game", "двадцать": "120 FPS", "кью": "привет Zqxv"}[word]
    submit(chat, raw)
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == raw and chat.history.toPlainText() == ""
    assert "фильтр" in chat.status.text().lower()


def test_phonetic_replacement_is_reprepared_and_rechecked(form):
    chat, registry, path = form
    enable(chat)
    save_filter_settings(FilterSettings(swear_words=["гейм"], swear_mode="replace", swear_replacement="hello"), path)
    submit(chat, "привет game")
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.args[0] == "привет хэлоу"
    assert chat.history.toPlainText().endswith("привет хэлоу")
    registry.reset_mock()
    prior = chat.history.toPlainText()
    save_filter_settings(FilterSettings(swear_words=["гейм", "хэлоу"], swear_mode="replace", swear_replacement="hello"), path)
    submit(chat, "привет game")
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.history.toPlainText() == prior


def test_email_replacement_and_mentions_never_leak_raw_address(form):
    chat, registry, path = form
    enable(chat)
    save_filter_settings(FilterSettings(link_mode="replace"), path)
    submit(chat, "@Alex hello viewer+tag@example.com")
    finish(chat)
    spoken = registry._get_engine.return_value.speak.call_args.args[0]
    assert spoken.startswith("Для ") and "хэлоу" in spoken and "ссылка" in spoken
    history = chat.history.toPlainText()
    assert "viewer" not in spoken and "viewer" not in history and "ссылка" in history
    assert "hello" in history
    registry.reset_mock()
    old = history
    save_filter_settings(FilterSettings(link_mode="skip"), path)
    submit(chat, "hello viewer+tag@example.com")
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.history.toPlainText() == old


@pytest.mark.parametrize("value", ["hello custom://notspoken.example", "foo\u200bbar", "FPS " * 120])
def test_residual_address_format_controls_and_expansion_fail_closed(form, value):
    chat, registry, _ = form
    enable(chat)
    submit(chat, value)
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.history.toPlainText() == "" and chat.input.text() == value


def test_missing_corrupt_resource_does_not_synthesize(form, monkeypatch):
    chat, registry, _ = form
    enable(chat)
    monkeypatch.setattr(mixed_ru_en, "load_lexicon", Mock(side_effect=mixed_ru_en.MixedInputError("lexicon_invalid")))
    submit(chat, "hello")
    finish(chat)
    registry._get_engine.assert_not_called()
    assert chat.input.text() == "hello" and not chat.history.toPlainText()
    assert "словарь" in chat.status.text().lower()


def test_snapshot_and_cancel_before_engine_creation(form, monkeypatch):
    chat, registry, path = form
    enable(chat)
    entered, release = threading.Event(), threading.Event()
    lex = mixed_ru_en.Lexicon()

    def load():
        entered.set()
        assert release.wait(2)
        return lex

    monkeypatch.setattr(mixed_ru_en, "load_lexicon", load)
    submit(chat, "hello")
    try:
        assert entered.wait(1)
        assert not chat.mixed_ok.isEnabled() and not chat.voice.isEnabled()
        save_filter_settings(FilterSettings(swear_words=["хэлоу"]), path)
        chat.stop()
    finally:
        release.set()
    finish(chat)
    registry._get_engine.assert_not_called()
    assert not chat.history.toPlainText() and chat.input.text() == "hello"
    submit(chat, "hello")
    finish(chat)
    registry._get_engine.assert_not_called()  # new policy snapshot is applied


def test_policy_and_voice_are_snapshotted_during_background_preparation(form, monkeypatch):
    chat, registry, path = form
    enable(chat)
    started, release = threading.Event(), threading.Event()
    lex = mixed_ru_en.Lexicon()

    def load():
        started.set()
        assert release.wait(2)
        return lex

    monkeypatch.setattr(mixed_ru_en, "load_lexicon", load)
    submit(chat, "hello")
    try:
        assert started.wait(1)
        save_filter_settings(FilterSettings(swear_words=["хэлоу"]), path)
        update_settings(path, lambda data: data.update({KEY: False}))
        chat.select_voice("silero_ru_aidar")
    finally:
        release.set()
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.args[:2] == ("хэлоу", VOICE)
    assert "hello" in chat.history.toPlainText()


def test_typographic_retry_requires_exact_final_approval(form):
    chat, registry, path = form
    registry._get_engine.return_value = Mock(spec=SileroEngine)
    enable(chat)
    save_filter_settings(FilterSettings(swear_words=["ну-ка"]), path)
    submit(chat, "hello ну‑ка")
    finish(chat)
    call = registry._get_engine.return_value.speak.call_args
    assert call.args[0] == "хэлоу ну‑ка" and not call.kwargs.get("allow_typographic_retry")
    submit(chat, "hello не‑надо")
    finish(chat)
    assert registry._get_engine.return_value.speak.call_args.kwargs.get("allow_typographic_retry") is True


def test_live_handler_unaffected_by_test_only_option(form):
    chat, _, path = form
    enable(chat)
    settings = FilterSettings(cooldown_seconds=0)
    controller = SimpleModeController(platform="twitch", filter_settings=settings)
    controller._engine_name = "silero"
    controller._voice_id = VOICE
    queue = asyncio.Queue()
    controller._make_handler(queue)(SimpleNamespace(user="fixture", message="привет game"))
    item = queue.get_nowait()
    assert "game" in str(item) and "гейм" not in str(item)


def test_packager_preserves_exact_resource_not_arbitrary_bin(tmp_path):
    from scripts import pack_portable as packer
    root = tmp_path / "stage"
    assets = root / "src/lindoma/tts/assets"
    assets.mkdir(parents=True)
    (assets.parent / "mixed_ru_en.py").write_text("# fixture\n", encoding="utf-8")
    shutil.copy2(mixed_ru_en.ASSET, assets / mixed_ru_en.ASSET.name)
    shutil.copy2(mixed_ru_en.ASSET.with_name("CMUDICT-LICENSE.txt"), assets / "CMUDICT-LICENSE.txt")
    (assets / "private.bin").write_bytes(b"fixture")
    out = tmp_path / "sample.zip"
    packer.pack(root, out)
    with zipfile.ZipFile(out) as archive:
        base = "src/lindoma/tts/assets/"
        assert hashlib.sha256(archive.read(base + "cmudict-v1.bin")).hexdigest() == mixed_ru_en.ASSET_SHA256
        assert base + "CMUDICT-LICENSE.txt" in archive.namelist()
        assert base + "private.bin" not in archive.namelist()
        assert base + "cmudict-v1.bin" in json.loads(archive.read(packer.MANIFEST))["files"]
    (assets / "cmudict-v1.bin").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="pronunciation resource"):
        packer.pack(root, tmp_path / "bad.zip")
