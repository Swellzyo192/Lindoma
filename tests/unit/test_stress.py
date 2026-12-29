"""Stress marks and the user's dictionary in the text for each kind of voice."""

from __future__ import annotations

import json
from typing import Any

import pytest

from lindoma.core import stress
from lindoma.core.message_filters import SWEAR_MODE_REPLACE, FilterSettings, MessageFilter
from lindoma.core.runtime import SimpleModeController
from lindoma.core.speech_text import phrase_text
from lindoma.core.stress import StressDictionaryError, apply_stress, parse_dictionary
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.silero_text import SileroInputError
from lindoma.user_paths import current

SILERO = "silero_ru_baya"
PIPER = "ru_RU-irina-medium"
EDGE = "ru-RU-SvetlanaNeural"


@pytest.mark.parametrize(
    ("voice", "expected"),
    [
        (SILERO, "прив+ет, з+амок"),
        ("silero_cis_ru_aigul", "прив+ет, з+амок"),
        ("silero_cis_ukr_igor", "прив+ет, за\u0301мок"),
        (PIPER, "приве\u0301т, за\u0301мок"),
        ("custom-ru_RU-anna-1", "приве\u0301т, за\u0301мок"),
        ("kokoro_ru_sveta", "приве\u0301т, за\u0301мок"),
        (EDGE, "привет, замок"),
        ("en_US-lessac-medium", "привет, замок"),
        ("af_heart", "привет, замок"),
    ],
)
def test_marks_are_written_for_the_voice(voice: str, expected: str) -> None:
    assert apply_stress("прив+ет, за\u0301мок", voice) == expected


@pytest.mark.parametrize("voice", [SILERO, PIPER, EDGE])
@pytest.mark.parametrize("text", ["2+2", "18+", "C++", "+", "+7", "кот+собака", "а+а+а", "a+b"])
def test_other_pluses_stay(voice: str, text: str) -> None:
    assert apply_stress(text, voice) == text


def test_dictionary_marks_only_words_without_a_mark() -> None:
    stress.save_dictionary({"замок": "з+амок", "елка": "+ёлка"})
    text = "Замок, зам+ок, замо\u0301к, замки, замок-музей. Елка"
    assert apply_stress(text, SILERO) == "З+амок, зам+ок, зам+ок, замки, з+амок-музей. +Ёлка"
    assert apply_stress("ЗАМОК", PIPER) == "За\u0301мок"
    assert apply_stress("замок", EDGE) == "замок"


def test_marks_do_not_exceed_the_text_limit() -> None:
    stress.save_dictionary({"я": "+я"})
    text = "я " * (MAX_TEXT_LIMIT // 2)
    assert apply_stress(text, SILERO) == text


@pytest.mark.parametrize("engine_voice", [("silero", SILERO), ("piper", PIPER)])
def test_marks_do_not_bypass_the_word_filter(engine_voice: tuple[str, str]) -> None:
    stress.save_dictionary({"замок": "з+амок"})
    word_filter = MessageFilter(FilterSettings(swear_words=["замок"]))
    for text in ("замок", "зам+ок", "замо\u0301к"):
        with pytest.raises(SileroInputError):
            phrase_text(text, *engine_voice, word_filter)


def test_replacement_phrase_is_stressed() -> None:
    stress.save_dictionary({"замок": "з+амок"})
    settings = FilterSettings(
        swear_words=["плохо"], swear_mode=SWEAR_MODE_REPLACE, swear_replacement="замок"
    )
    assert phrase_text("плохо 2", "silero", SILERO, MessageFilter(settings)) == "з+амок два"


@pytest.mark.parametrize(
    ("engine", "voice"), [("silero", SILERO), ("piper", PIPER), ("edge", EDGE)]
)
def test_stream_and_test_chat_say_the_same(
    engine: str, voice: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    stress.save_dictionary({"замок": "з+амок"})
    spoken: list[str] = []

    class _Speaker:
        def synthesize(self, text: str) -> None:
            spoken.append(text)

    def speaker(_controller: SimpleModeController, _voice_id: str) -> _Speaker:
        return _Speaker()

    monkeypatch.setattr(SimpleModeController, "_speaker", speaker)
    controller: Any = SimpleModeController(engines={})
    controller._engine_name = engine
    controller._synthesize("замок и зам+ок, 2+2", voice)
    assert spoken == [phrase_text("замок и зам+ок, 2+2", engine, voice, MessageFilter())]


def test_dictionary_is_parsed() -> None:
    text = "Замок = з+амок\n\n  елка=ё\u0301лка  "
    assert parse_dictionary(text) == {"замок": "з+амок", "елка": "+ёлка"}
    assert parse_dictionary("") == {}


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("замок", "format"),
        ("castle = c+astle", "not_a_word"),
        ("два слова = дв+а слова", "not_a_word"),
        ("а" * 65 + " = +" + "а" * 65, "not_a_word"),
        ("замок = замок", "no_mark"),
        ("замок = +замок", "no_mark"),
        ("замок = з+ам+ок", "no_mark"),
        ("замок = з+амки", "other_word"),
        ("КОТ = к+от", "duplicate"),
    ],
)
def test_unusable_line_is_named(line: str, code: str) -> None:
    with pytest.raises(StressDictionaryError) as error:
        parse_dictionary(f"кот = к+от\n{line}")
    assert (error.value.line, error.value.code) == (2, code)


def test_dictionary_size_is_limited() -> None:
    words = [first + second for first in "бвгдежзиклмнопрст" for second in "бвгдежзиклмнопрст"]
    lines = [f"{word}а = {word}+а" for word in words]
    assert len(parse_dictionary("\n".join(lines[:256]))) == 256
    with pytest.raises(StressDictionaryError) as error:
        parse_dictionary("\n".join(lines[:257]))
    assert (error.value.line, error.value.code) == (257, "too_many")


def test_dictionary_of_the_release_candidate_is_used() -> None:
    saved = {
        "accent_modes": {"silero_cis": "manual"},
        "accent_dictionary": {"замок": "з+амок", "сломано": "нет", "кот": 1},
    }
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert stress.load_dictionary() == {"замок": "з+амок"}
    assert apply_stress("замок", SILERO) == "з+амок"
    stress.save_dictionary({"кот": "к+от"})
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "accent_modes": {"silero_cis": "manual"},
        "accent_dictionary": {"кот": "к+от"},
    }


def test_foreign_dictionary_format_is_ignored() -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"accent_dictionary": ["замок"]}', encoding="utf-8")
    assert stress.load_dictionary() == {}


def test_shared_english_entries_are_explicit_and_match_only_words() -> None:
    from lindoma.core.mixed_preview import prepare_preview
    from lindoma.core.settings_store import update_settings

    update_settings(
        current().settings_file,
        lambda data: data.update(english_pronunciation_aliases_v1={"raid": "рейд"}),
    )
    text = "пишу RAID rail раid raid2 raid_more raid.py raid-day"
    baseline = text.replace("raid2", "raid два")
    assert prepare_preview(text, "silero", SILERO, MessageFilter(), mixed=False).spoken == baseline
    stress.save_dictionary(parse_dictionary("raid = рэйд"))
    assert phrase_text(text, "silero", SILERO, MessageFilter()) == baseline.replace("RAID", "рэйд")
    assert phrase_text(text, "edge", EDGE, MessageFilter()) == text
    assert phrase_text(text, "piper", PIPER, MessageFilter()) == text


def test_shared_dictionary_saves_both_kinds_without_overwriting_other_edits() -> None:
    stress.save_dictionary(parse_dictionary("рейд = р+ейд\nraid = рэйд"))
    first = stress.load_dictionary(strict=True)
    other = {**first, "twitch": "твич"}
    stress.save_dictionary(other, previous=first)
    with pytest.raises(stress.StressDictionaryChangedError):
        stress.save_dictionary({"рейд": "р+ейд"}, previous=first)
    assert stress.load_dictionary(strict=True) == other


def test_shared_dictionary_bounds_and_checks_transformed_replacement() -> None:
    stress.save_dictionary(parse_dictionary("a = " + "а" * 100 + "\nraid = маркер\nword = слово"))
    with pytest.raises(SileroInputError, match="expanded_length"):
        phrase_text("a " * 11, "silero", SILERO, MessageFilter())
    settings = FilterSettings(
        swear_words=["маркер"], swear_mode=SWEAR_MODE_REPLACE, swear_replacement="word"
    )
    assert phrase_text("это raid", "silero", SILERO, MessageFilter(settings)) == "это слово"
    settings.swear_replacement = "raid"
    with pytest.raises(SileroInputError, match="replacement_invalid"):
        phrase_text("это raid", "silero", SILERO, MessageFilter(settings))
