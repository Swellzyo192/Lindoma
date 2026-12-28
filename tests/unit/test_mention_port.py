from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from lindoma.core import voice_downloader
from lindoma.core.community_voices import CommunityVoice, save_local_voice
from lindoma.core.mention_speech import (
    MentionSettings,
    load,
    mention_spans,
    render,
    safe_prefix,
    save,
)
from lindoma.core.message_filters import FilterSettings, MessageFilter, save_filter_settings
from lindoma.core.speech_text import phrase_text
from lindoma.tts.silero_text import SileroInputError

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("mode", "russian", "expected"),
    [
        ("for", True, "Для Alex и Mira: привет!"),
        ("addressed", True, "Обращение к Alex и Mira: привет!"),
        ("name", True, "Alex Mira, привет!"),
        ("legacy", True, "Собака Alex Собака Mira, привет!"),
        ("custom", True, "Ответ для Alex и Mira: привет!"),
        ("for", False, "For Alex and Mira: привет!"),
        ("addressed", False, "Addressed to Alex and Mira: привет!"),
        ("legacy", False, "at Alex at Mira, привет!"),
    ],
)
def test_modes(mode: str, *, russian: bool, expected: str) -> None:
    assert (
        render(
            "@Alex @Mira, привет!",
            MentionSettings(mode, "Ответ для"),
            russian=russian,
            platform="twitch",
        )
        == expected
    )


def test_spans_do_not_reinterpret_email_or_links() -> None:
    text = "viewer@example.test @Alex https://example.test/@Mira"
    assert mention_spans(text, "twitch") == ((20, 25),)
    assert mention_spans("привет @名字", "youtube") == ((7, 10),)
    assert not mention_spans("привет @名字", "twitch")
    assert safe_prefix("до @Alex123 привет", 8, "twitch") == "до"
    assert not mention_spans("5@5 @@Alex @Alex/path", "twitch")
    assert (
        render("смотри @Alex, ок", MentionSettings(), russian=True, platform="twitch")
        == "смотри Alex, ок"
    )


def test_modes_persist_and_invalid_prefix_is_not_saved(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    assert load(path) == MentionSettings()
    settings = MentionSettings("custom", "Ответ для")
    save(settings, path)
    assert load(path) == settings
    save_filter_settings(FilterSettings(swear_words=["маяк"]), path)
    with pytest.raises(ValueError, match="filter"):
        save(replace(settings, prefix="маяк"), path)
    assert load(path) == settings


def test_moderation_rechecked_after_mention_rendering() -> None:
    checker = MessageFilter(FilterSettings(swear_words=["Для"]), platform="twitch")
    with pytest.raises(SileroInputError):
        phrase_text("@Alex привет", "piper", "ru_RU-irina-medium", checker)


@pytest.mark.parametrize(
    ("name", "language", "prefix"),
    [("Irina.onnx", "ru", "Для"), ("ru_RU-alias.onnx", "en", "For")],
)
def test_imported_voice_uses_its_registered_language(
    name: str, language: str, prefix: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_downloader, "PIPER_CACHE_DIR", tmp_path)
    voice = CommunityVoice("", "", name, language, 1, "a" * 64, 1, "b" * 64)
    save_local_voice(voice, tmp_path, lambda: None)
    checker = MessageFilter(FilterSettings(), platform="twitch")
    assert phrase_text("@Alex привет", "piper", voice.id, checker) == f"{prefix} Alex: привет"
