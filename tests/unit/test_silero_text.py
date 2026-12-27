"""Silero text preparation and the repeated word check on its result."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import Mock

import pytest

from lindoma.core.message_filters import SWEAR_MODE_REPLACE, FilterSettings, MessageFilter
from lindoma.core.speech_text import checked_silero_text
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.instance import InstanceConfig, TTSInstance
from lindoma.tts.silero_engine import SileroEngine
from lindoma.tts.silero_text import (
    SileroInputError,
    normalize_silero_text,
    prepare_silero_speech,
)
from lindoma.tts.silero_worker import MAX_TEXT
from lindoma.voices.model import VoiceSource

VOICE = "silero_ru_baya"


@pytest.mark.parametrize("voice", [VOICE, "silero_cis_ru_aigul"])
@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("ё" * 500, "йо" * 500),
        ("ё", "йо"),
        ("Ё!", "Йо!"),
        ("GG, ёё", "GG, йойо"),
        ("е\u0308", "йо"),
        ("ёлка", "ёлка"),
    ],
)
def test_yo_without_other_letters_is_spelled(text: str, spoken: str, voice: str) -> None:
    assert prepare_silero_speech(text, voice) == spoken


@pytest.mark.parametrize(
    "text", ["+ёлка, Ёж и ruChat42: 20%!", "за́мок", "<speak>A&B</speak>", "№ 24, 5 GHz"]
)
def test_plain_text_is_unchanged(text: str) -> None:
    assert normalize_silero_text(text) == text


@pytest.mark.parametrize("separator", ["😀", "\x00", "\ufe0f", "👩\u200d💻", "\n\t"])
def test_emoji_and_controls_separate_words(separator: str) -> None:
    assert normalize_silero_text(f"до{separator}после") == "до после"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("жду **", "жду"),
        ("х**ня", "хня"),
        ("**важно** и *тихо*", "важно и тихо"),
        ("привет ^_^", "привет _"),
        ("2**3, 2^3", "2 3, 2 3"),
    ],
)
def test_markup_of_the_model_is_dropped(text: str, expected: str) -> None:
    assert normalize_silero_text(text) == expected


def test_word_split_by_markup_is_blocked() -> None:
    with pytest.raises(SileroInputError) as error:
        checked_silero_text("за**мок", VOICE, make_filter("замок"))
    assert error.value.code == "blocked_word"


@pytest.mark.parametrize("invisible", ["\u200b", "\u00ad", "\u200d", "\u202e"])
def test_invisible_characters_do_not_split_a_word(invisible: str) -> None:
    assert normalize_silero_text(f"при{invisible}вет") == "привет"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "no_speech"),
        ("😎", "no_speech"),
        ("https://example.com/abc", "no_speech"),
        ("!!!", "no_speech"),
        ("lol GG", "unreadable"),
        ("а" * 1001, "input_length"),
        ("7" * 500, "expanded_length"),
        ("ё" * 501, "expanded_length"),
    ],
)
def test_unspeakable_text_has_a_code(text: str, code: str) -> None:
    with pytest.raises(SileroInputError) as error:
        prepare_silero_speech(text, VOICE)
    assert error.value.code == code


def test_limit_matches_the_worker() -> None:
    assert MAX_TEXT_LIMIT == MAX_TEXT
    assert len(prepare_silero_speech("я" * MAX_TEXT, VOICE)) == MAX_TEXT


@pytest.mark.parametrize(
    ("voice", "expected"),
    [
        (VOICE, "да сорок два"),
        ("silero_cis_ru_aigul", "да сорок два"),
        ("silero_cis_kaz_zhadyra", "да 42"),
    ],
)
def test_only_russian_silero_voices_spell_numbers(voice: str, expected: str) -> None:
    assert prepare_silero_speech("да 42", voice) == expected


@pytest.mark.parametrize(
    ("voice", "readable", "unreadable"),
    [
        (VOICE, "lol привет", "lol"),
        ("silero_cis_kaz_zhadyra", "сәлем 42", "42"),
        ("silero_cis_aze_gamat", "Salam", "გამარჯობა"),
        ("silero_cis_uzb_saida", "Salom", "42"),
        ("silero_cis_kat_vika", "გამარჯობა", "hello"),
        ("silero_cis_hye_zara", "Բարև", "hello"),
    ],
)
def test_voice_needs_a_letter_it_reads(voice: str, readable: str, unreadable: str) -> None:
    assert prepare_silero_speech(readable, voice) == readable
    with pytest.raises(SileroInputError) as error:
        prepare_silero_speech(unreadable, voice)
    assert error.value.code == "unreadable"


def make_filter(*words: str, mode: str = "skip") -> MessageFilter:
    return MessageFilter(FilterSettings(swear_words=list(words), swear_mode=mode), clock=lambda: 0)


@pytest.mark.parametrize(
    ("text", "word"),
    [("е\u0308лка", "ёлка"), ("42", "сорок"), ("42", "42"), ("при\u200bвет", "привет")],
)
def test_word_revealed_by_preparation_is_blocked(text: str, word: str) -> None:
    with pytest.raises(SileroInputError) as error:
        checked_silero_text(text, VOICE, make_filter(word))
    assert error.value.code == "blocked_word"


def test_clean_text_is_returned_as_spoken() -> None:
    assert checked_silero_text("у меня 42 😀", VOICE, make_filter("сто")) == "у меня сорок два"


def test_replacement_after_expansion_is_spoken() -> None:
    word_filter = make_filter("сорок", mode=SWEAR_MODE_REPLACE)
    assert checked_silero_text("код 42", VOICE, word_filter) == "код два"


def test_recheck_ignores_and_keeps_the_cooldown() -> None:
    word_filter = make_filter()
    word_filter.mark_seen("viewer")
    assert checked_silero_text("42", VOICE, word_filter) == "сорок два"
    assert word_filter.check("viewer", "42").reason_code == "cooldown"
    assert word_filter.check("other", "42").action == "keep"


@pytest.mark.parametrize("text", ["+79991234567 и 500$", "1.5к, 2й раз, 5м", "23.12.2026 в 12:05"])
def test_preparing_twice_changes_nothing(text: str) -> None:
    prepared = prepare_silero_speech(text, VOICE)
    assert prepare_silero_speech(prepared, VOICE) == prepared


def test_unreadable_text_does_not_break_an_api_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SileroEngine, "is_ready", Mock(return_value=True))
    instance: Any = TTSInstance(InstanceConfig("local", VOICE, VoiceSource.SILERO))
    with pytest.raises(SileroInputError):
        asyncio.run(instance.speak("😀"))
    assert instance.can_speak
