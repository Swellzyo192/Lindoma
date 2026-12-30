"""Russian stress marks and the streamer's English-to-Russian pronunciations.

A mark is "+" before the stressed vowel or an acute after it: "прив+ет", "приве́т".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, cast

from lindoma.core.community_voices import custom_name
from lindoma.core.settings_store import load_settings, read_settings, update_settings
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.user_paths import current

MAX_ENTRIES = 256
MAX_WORD_LENGTH = 64
MAX_PRONUNCIATION = 128
ACUTE = "\u0301"

PRONUNCIATION = "pronunciation"
FORMAT = "format"
NOT_A_WORD = "not_a_word"
NO_MARK = "no_mark"
OTHER_WORD = "other_word"
DUPLICATE = "duplicate"
TOO_MANY = "too_many"

_KEY = "accent_dictionary"
_ENGLISH_KEY = "spoken_english_words"
_ENGLISH_TOKEN = re.compile(r"[\w\u0300-\u036f]+(?:[.'’-][\w\u0300-\u036f]+)*")
_SILERO = "silero_"
_SILERO_RUSSIAN = ("silero_ru_", "silero_cis_ru_")
# Edge is left out: nothing confirms that it follows the acute.
_ACUTE_VOICES = ("ru_", "kokoro_ru_")

_VOWEL = "[аеёиоуыэюя]"
_LETTER = "[а-яё]"
_WORD = re.compile(rf"(?<![\w{ACUTE}]){_LETTER}+(?![\w{ACUTE}])", re.IGNORECASE)
_PLUS_MARK = re.compile(
    rf"(?<![\w+{ACUTE}])({_LETTER}*)\+({_VOWEL})({_LETTER}*)(?![\w+{ACUTE}])", re.IGNORECASE
)
_ACUTE_MARK = re.compile(rf"({_VOWEL}){ACUTE}", re.IGNORECASE)


class StressDictionaryError(ValueError):
    """An unusable line of the dictionary; ``code`` is one of the constants above."""

    def __init__(self, line: int, code: str) -> None:
        self.line = line
        self.code = code
        super().__init__(code)


def _english_word(word: str) -> bool:
    return word.isascii() and word.isalpha() and len(word) <= MAX_WORD_LENGTH


def _english_pronunciation(value: str) -> bool:
    return 0 < len(value) <= MAX_PRONUNCIATION and all(
        _WORD.fullmatch(part) or _PLUS_MARK.fullmatch(part)
        for part in value.replace("-", " ").split(" ")
    )


def _entry_problem(word: str, marked: str) -> str | None:
    if not _WORD.fullmatch(word) or len(word) > MAX_WORD_LENGTH:
        return NOT_A_WORD
    if not _PLUS_MARK.fullmatch(marked):
        return NO_MARK
    if marked.replace("+", "").replace("ё", "е") != word.replace("ё", "е"):
        return OTHER_WORD
    return None


def parse_dictionary(text: str) -> dict[str, str]:
    """Read "word = w+ord" lines; StressDictionaryError at the first unusable one."""
    entries: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        word, separator, marked = (part.strip() for part in line.lower().partition("="))
        marked = _ACUTE_MARK.sub(r"+\1", marked)
        if not separator:
            problem = FORMAT
        elif _english_word(word):
            problem = None if _english_pronunciation(marked) else PRONUNCIATION
        else:
            problem = _entry_problem(word, marked)
        if word in entries:
            problem = DUPLICATE
        elif len(entries) == MAX_ENTRIES:
            problem = TOO_MANY
        if problem:
            raise StressDictionaryError(number, problem)
        entries[word] = marked
    return entries


def _usable_entries(settings: dict[str, Any]) -> dict[str, str]:
    saved = settings.get(_KEY)
    if not isinstance(saved, Mapping):
        return {}
    return {
        word: marked
        for word, marked in cast("Mapping[str, object]", saved).items()
        if isinstance(marked, str) and _entry_problem(word, marked) is None
    }


def _english_entries(settings: Mapping[str, object]) -> dict[str, str]:
    saved = settings.get(_ENGLISH_KEY)
    if not isinstance(saved, dict):
        return {}
    mapping = cast("dict[str, object]", saved)
    if len(mapping) > MAX_ENTRIES:
        return {}
    return {
        word: spoken
        for word, spoken in mapping.items()
        if _english_word(word) and isinstance(spoken, str) and _english_pronunciation(spoken)
    }


def load_dictionary(*, for_speech: bool = False) -> dict[str, str]:
    reader = read_settings if for_speech else load_settings
    data = reader(current().settings_file)
    return _usable_entries(data) | _english_entries(data)


def save_dictionary(entries: dict[str, str]) -> None:
    def write(settings: dict[str, object]) -> None:
        # Keep the stress field readable by older versions and leave preview-only aliases alone.
        settings[_KEY] = {k: v for k, v in entries.items() if not _english_word(k)}
        english = {k: v for k, v in entries.items() if _english_word(k)}
        if english:
            settings[_ENGLISH_KEY] = english
        else:
            settings.pop(_ENGLISH_KEY, None)

    update_settings(current().settings_file, write)


def replace_english(text: str, words: Mapping[str, str]) -> str:
    if not words:
        return text
    return _ENGLISH_TOKEN.sub(
        lambda m: words.get(m.group().lower(), m.group()) if m.group().isascii() else m.group(),
        text,
    )


def _with_dictionary(text: str, entries: dict[str, str]) -> str:
    """Add an acute to the words of the dictionary that have none."""

    def stressed(match: re.Match[str]) -> str:
        word = match.group()
        marked = entries.get(word.lower())
        if marked is None:
            return word
        spoken = _PLUS_MARK.sub(rf"\1\2{ACUTE}\3", marked)
        return spoken.capitalize() if word[0].isupper() else spoken

    result = _WORD.sub(stressed, text)
    return result if len(result) <= MAX_TEXT_LIMIT else text


def apply_stress(text: str, voice_id: str, words: dict[str, str] | None = None) -> str:
    """Write the stress the way the voice understands it, or drop the marks."""
    if voice_id.startswith(_SILERO) and not voice_id.startswith(_SILERO_RUSSIAN):
        return text
    text = _PLUS_MARK.sub(rf"\1\2{ACUTE}\3", text)
    silero = voice_id.startswith(_SILERO_RUSSIAN)
    if not silero and not (custom_name(voice_id) or voice_id).startswith(_ACUTE_VOICES):
        return _ACUTE_MARK.sub(r"\1", text)
    if words is None:
        words = _usable_entries(read_settings(current().settings_file))
    text = _with_dictionary(text, words)
    return _ACUTE_MARK.sub(r"+\1", text) if silero else text
