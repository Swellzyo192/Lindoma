"""Silero text preparation and the repeated word check on its result."""

from __future__ import annotations

import pytest

from lindoma.core.message_filters import SWEAR_MODE_REPLACE, FilterSettings, MessageFilter
from lindoma.core.speech_text import checked_silero_text
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.silero_text import (
    SileroInputError,
    normalize_silero_text,
    prepare_silero_speech,
)
from lindoma.tts.silero_worker import MAX_TEXT

VOICE = "silero_ru_baya"


@pytest.mark.parametrize(
    "text", ["+ёлка, Ёж и ruChat42: 20%!", "за́мок", "<speak>A&B</speak>", "№ 24, 5 GHz"]
)
def test_plain_text_is_unchanged(text: str) -> None:
    assert normalize_silero_text(text) == text


@pytest.mark.parametrize("separator", ["😀", "\x00", "\ufe0f", "👩\u200d💻", "\n\t"])
def test_emoji_and_controls_separate_words(separator: str) -> None:
    assert normalize_silero_text(f"до{separator}после") == "до после"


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
        ("а" * 1001, "input_length"),
        ("7" * 500, "expanded_length"),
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
        (VOICE, "сорок два"),
        ("silero_cis_ru_aigul", "сорок два"),
        ("silero_cis_uz_example", "42"),
        ("edge-test", "42"),
    ],
)
def test_only_russian_silero_voices_spell_numbers(voice: str, expected: str) -> None:
    assert prepare_silero_speech("42", voice) == expected


def make_filter(*words: str, mode: str = "skip") -> MessageFilter:
    return MessageFilter(FilterSettings(swear_words=list(words), swear_mode=mode), clock=lambda: 0)


@pytest.mark.parametrize(
    ("text", "word"),
    [("е\u0308лка", "ёлка"), ("42", "сорок"), ("42", "42"), ("при\u200bвет", "привет")],
)
def test_word_revealed_by_preparation_is_blocked(text: str, word: str) -> None:
    decision = checked_silero_text(text, VOICE, make_filter(word))
    assert (decision.action, decision.text, decision.reason_code) == ("skip", "", "blocked_word")


def test_clean_text_is_returned_as_spoken() -> None:
    decision = checked_silero_text("у меня 42 😀", VOICE, make_filter("сто"))
    assert (decision.action, decision.text) == ("keep", "у меня сорок два")


def test_replacement_after_expansion_is_spoken() -> None:
    word_filter = make_filter("сорок", mode=SWEAR_MODE_REPLACE)
    assert checked_silero_text("код 42", VOICE, word_filter).text == "код *** два"


def test_recheck_ignores_and_keeps_the_cooldown() -> None:
    word_filter = make_filter()
    word_filter.mark_seen("viewer")
    assert checked_silero_text("42", VOICE, word_filter).action == "keep"
    assert word_filter.check("viewer", "42").reason_code == "cooldown"
    assert word_filter.check("other", "42").action == "keep"
