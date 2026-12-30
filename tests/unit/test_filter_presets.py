"""Preset word sets, the replacement phrase and the matching rules."""

from __future__ import annotations

import time

import pytest

from lindoma.core.filter_presets import PRESET_IDS, PRESETS, FilterPreset
from lindoma.core.message_filters import (
    MAX_SWEAR_WORDS,
    SWEAR_MODE_REPLACE,
    FilterDecision,
    FilterSettings,
    MessageFilter,
)

ALL_TWITCH = ["twitch_profanity", "twitch_insults"]


def check(text: str, settings: FilterSettings, platform: str | None = "twitch") -> FilterDecision:
    return MessageFilter(settings, platform=platform).check("viewer", text)


def presets(text: str) -> FilterDecision:
    return check(text, FilterSettings(preset_ids=ALL_TWITCH))


def replaced(text: str, phrase: str, *words: str) -> FilterDecision:
    settings = FilterSettings(
        swear_words=list(words),
        swear_mode=SWEAR_MODE_REPLACE,
        swear_replacement=phrase,
        preset_ids=ALL_TWITCH,
    )
    return check(text, settings)


@pytest.mark.parametrize("preset", PRESETS, ids=PRESET_IDS)
def test_preset_applies_only_when_enabled_and_on_its_platform(preset: FilterPreset) -> None:
    other = "youtube" if preset.platform == "twitch" else "twitch"
    enabled = FilterSettings(preset_ids=[preset.id])
    for term in preset.terms:
        assert check(term.upper(), enabled, preset.platform).reason_code == "blocked_preset"
    word = preset.terms[0]
    assert check(word, enabled, other).action == "keep"
    assert check(word, enabled, None).action == "keep"
    assert check(word, FilterSettings(), preset.platform).action == "keep"


@pytest.mark.parametrize(
    "text",
    [
        "Scunthorpe grasshopper cocktail shitake mishit bullshitter Fuckingston",
        "класс употребляй хлебать погребать требы команда мандат скипидар",
        "оскорблять употреблять тебе бляха психуй страхуй подстрахуйте",
        "ублюдочный мразью мудаковатый",
        "текст_хуй хуй123",
        "you are. worthless",
        "страх+уй",
    ],
)
def test_ordinary_and_unlisted_words_pass(text: str) -> None:
    assert presets(text).action == "keep"


@pytest.mark.parametrize(
    "text",
    [
        "[ЁБАНЫЕ]",
        "«ебаные»",
        "е\u0308баные",
        "ты позо\u0301рище",
        "ху\u200bй",
        "пизд+ец",
        "+Ёбаный",
        "ты позор+ище",
        "f\u00aduck",
        "what\u00a0the   FUCK",
    ],
)
def test_spelling_variants_are_caught(text: str) -> None:
    assert presets(text).reason_code == "blocked_preset"


def test_stressed_word_is_replaced_and_other_plus_signs_stay() -> None:
    text = "(+ОКНО) пров+ерка сл+ово, C++ 2+3"
    assert replaced(text, "скрыто", "окно", "проверка").text == "(скрыто) скрыто сл+ово, C++ 2+3"
    assert replaced("C++ а+б пров+ерка", "x", "C++", "а+б", "пров+ерка").text == "x x x"


def test_replacement_can_contain_an_unblocked_longer_word() -> None:
    assert replaced("крол", "КРОЛик", "крол").text == "КРОЛик"


def test_phrase_with_a_stressed_blocked_word_is_refused() -> None:
    assert replaced("крол", "кр+ол", "крол").reason_code == "replacement_invalid"


@pytest.mark.parametrize("phrase", ["сигнал", r"\1", r"\g<0>", "$1"])
def test_phrase_is_inserted_literally(phrase: str) -> None:
    assert replaced("x КРОЛ, крол!", phrase, "крол").text == f"x {phrase}, {phrase}!"


def test_longest_phrase_wins_and_the_rest_is_kept() -> None:
    assert replaced("Ну what the fuck!", "скрыто").text == "Ну скрыто!"
    assert replaced("x very shit!", "скрыто", "very", "very shit").text == "x скрыто!"


@pytest.mark.parametrize(
    ("text", "phrase", "words"),
    [
        ("a крол", "", ["крол"]),
        ("a крол", "(КРОЛ)", ["крол"]),
        ("a крол", "fuck", ["крол"]),
        ("x крол", "другой", ["крол", "x другой"]),
    ],
)
def test_phrase_that_forms_a_blocked_word_hides_the_message(
    text: str, phrase: str, words: list[str]
) -> None:
    decision = replaced(text, phrase, *words)
    assert (decision.text, decision.reason_code) == ("", "replacement_invalid")


def test_replaced_text_is_bounded() -> None:
    assert len(replaced("а " * 400, "х" * 80, "а").text) == 1000


def test_worst_case_matching_is_fast() -> None:
    words = [f"слово{number}" for number in range(MAX_SWEAR_WORDS)]
    settings = FilterSettings(swear_words=words, preset_ids=ALL_TWITCH)
    check("прогрев", settings)
    for unit in ("слово", "fuc ", "what the ", "а", "+а", "+", "what" + " " * 100):
        text = (unit * 4096)[:4096]
        started = time.process_time()
        check(text, settings)
        assert time.process_time() - started < 0.5
