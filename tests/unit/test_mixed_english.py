"""Both sides of the experimental Test Chat filter, using synthetic messages."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.core.mixed_preview import PreviewPhrase, prepare_preview
from lindoma.core.speech_text import phrase_text
from lindoma.tts import mixed_ru_en
from lindoma.tts.english_lexicon import ASSET, LEXICON, Lexicon, load_lexicon
from lindoma.tts.silero_engine import SILERO_VOICE_IDS
from lindoma.tts.silero_text import SileroInputError

if TYPE_CHECKING:
    from pathlib import Path

VOICE = "silero_ru_baya"


def _preview(text: str, settings: FilterSettings, *, voice: str = VOICE) -> PreviewPhrase:
    return prepare_preview(text, "silero", voice, MessageFilter(settings), mixed=True)


@pytest.mark.parametrize("voice", SILERO_VOICE_IDS)
def test_selected_ru_voice(voice: str) -> None:
    result = _preview("го next game, 120 FPS!", FilterSettings(), voice=voice)
    assert result == PreviewPhrase(
        "го некст гейм, сто двадцать эф пи эс!", "го next game, 120 FPS!"
    )


@pytest.mark.parametrize("word", ["game", "гейм", "двадцать", "кью"])
def test_original_phonetic_numeric_or_unknown_moderation(word: str) -> None:
    with pytest.raises(SileroInputError, match="blocked_word"):
        _preview("привет game 120 zqxv", FilterSettings(swear_words=[word]))


def test_replacement_is_itself_prepared_moderated_and_displayed() -> None:
    settings = FilterSettings(swear_words=["гейм"], swear_mode="replace", swear_replacement="hello")
    assert _preview("привет game", settings) == PreviewPhrase("привет хэлоу", "привет хэлоу")
    settings.swear_words.append("хэлоу")
    with pytest.raises(SileroInputError, match="replacement_invalid"):
        _preview("привет game", settings)


def test_full_message_precedes_limit_and_replacements_keep_private_data_hidden() -> None:
    with pytest.raises(SileroInputError, match="blocked_word"):
        _preview("привет hello хвост", FilterSettings(test_text_limit=6, swear_words=["хвост"]))
    result = _preview("hello user@example.com", FilterSettings(link_mode="replace"))
    assert result == PreviewPhrase("хэлоу ссылка", "hello ссылка")


@pytest.mark.parametrize(
    "text", ["foo\u200bbar", "a@localhost", "example．invalid", "custom://hidden"]
)
def test_leftover_protected_input_is_not_spelled_out(text: str) -> None:
    with pytest.raises(SileroInputError, match="english_protected_input"):
        _preview(text, FilterSettings())


def test_unaffected_engines_and_disabled_paths_never_load_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable() -> Lexicon:
        raise AssertionError

    monkeypatch.setattr(mixed_ru_en, "load_lexicon", unavailable)
    policy = MessageFilter(FilterSettings())
    text = "привет game"
    combinations = [
        ("silero", VOICE, False),
        ("silero_cis", "silero_cis_ru_baya", True),
        ("piper", "ru_irina", True),
    ]
    for engine, voice, enabled in combinations:
        result = prepare_preview(text, engine, voice, policy, mixed=enabled)
        assert result.spoken == phrase_text(text, engine, voice, policy) == text


def test_missing_corrupt_resource_and_license(tmp_path: Path) -> None:
    path = tmp_path / "dictionary"
    with pytest.raises(SileroInputError, match=LEXICON):
        Lexicon(path)
    path.write_bytes(b"damaged")
    with pytest.raises(SileroInputError, match=LEXICON):
        Lexicon(path)
    assert "Carnegie Mellon" in ASSET.with_name("CMUDICT-LICENSE.txt").read_text()


def test_lexicon_variants_and_normal_text() -> None:
    lexicon = load_lexicon()
    assert {"R EH1 D", "R IY1 D"} <= set(lexicon.variants("read"))
    assert lexicon.variants("'bout")
    assert lexicon.variants("zywicki")
    assert not lexicon.variants("zzqxzzq")
    assert mixed_ru_en.render("Ёлка! I don’t know.") == "Ёлка! ай доунт ноу."
    assert (
        mixed_ru_en.render("русский-game CS2 RTX4090") == "русский - гейм си эс два эр ти экс 4090"
    )
    assert mixed_ru_en.render("привет hеllo 123") == "привет неизвестное слово 123"
    with pytest.raises(SileroInputError, match="expanded_length"):
        mixed_ru_en.render("FPS " * 220)
    with pytest.raises(SileroInputError, match="input_length"):
        mixed_ru_en.render("x" * 1001)


def test_everyday_english_corpus_is_covered_without_network() -> None:
    words = [
        "hello",
        "morning",
        "afternoon",
        "evening",
        "good",
        "night",
        "day",
        "today",
        "tomorrow",
        "yesterday",
        "later",
        "soon",
        "morning",
        "people",
        "friend",
        "family",
        "child",
        "children",
        "mother",
        "father",
        "parents",
        "brother",
        "sister",
        "house",
        "home",
        "apartment",
        "room",
        "bed",
        "door",
        "window",
        "kitchen",
        "table",
        "chair",
        "phone",
        "computer",
        "book",
        "paper",
        "pen",
        "money",
        "time",
        "week",
        "month",
        "year",
        "hour",
        "minute",
        "second",
        "happy",
        "sad",
        "tired",
        "hungry",
        "thirsty",
        "angry",
        "sorry",
        "please",
        "thank",
        "thanks",
        "welcome",
        "listen",
        "speak",
        "read",
        "write",
        "see",
        "hear",
        "know",
        "think",
        "feel",
        "want",
        "need",
        "like",
        "love",
        "work",
        "walk",
        "run",
        "eat",
        "drink",
        "sleep",
        "wake",
        "open",
        "close",
        "start",
        "stop",
        "come",
        "go",
        "look",
        "wait",
        "find",
        "give",
        "take",
        "make",
        "use",
        "change",
        "keep",
        "learn",
        "help",
        "play",
        "watch",
        "study",
        "remember",
        "forget",
        "understand",
        "explain",
        "answer",
        "question",
        "problem",
        "idea",
        "message",
        "person",
        "coffee",
        "tea",
        "water",
        "milk",
        "bread",
        "apple",
        "orange",
        "banana",
        "fruit",
        "food",
        "breakfast",
        "lunch",
        "dinner",
        "soup",
        "rice",
        "meat",
        "salad",
        "sugar",
        "salt",
        "weather",
        "sunny",
        "rainy",
        "cold",
        "warm",
        "hot",
        "cool",
        "clothes",
        "shoes",
        "jacket",
        "summer",
        "winter",
        "spring",
        "autumn",
        "beach",
        "mountain",
        "park",
        "shop",
        "market",
        "station",
        "train",
        "bus",
        "plane",
        "street",
        "city",
        "country",
        "music",
        "movie",
        "picture",
        "game",
        "beautiful",
        "important",
        "new",
        "old",
        "big",
        "small",
        "long",
        "short",
        "quick",
        "easy",
        "difficult",
        "right",
        "wrong",
        "clean",
        "dirty",
        "nice",
        "ready",
    ]
    assert len(set(words)) >= 150
    for word in words:
        assert load_lexicon().variants(word), word
        spoken = mixed_ru_en.render(word)
        assert spoken != "неизвестное слово"
        assert not any(char.isascii() and char.isalpha() for char in spoken)
