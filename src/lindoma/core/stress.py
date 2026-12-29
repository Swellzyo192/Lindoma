"""Word stress in Russian speech: marks in messages and the user's dictionary.

A mark is "+" before the stressed vowel or an acute after it: "прив+ет", "приве́т".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import cast

from lindoma.core.community_voices import custom_name
from lindoma.core.english_aliases import valid_pronunciation
from lindoma.core.settings_store import (
    SettingsFormatError,
    load_settings,
    read_settings,
    update_settings,
)
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.user_paths import current

MAX_ENTRIES = 256
MAX_WORD_LENGTH = 64
MAX_DICTIONARY_TEXT = 65536
ACUTE = "\u0301"

FORMAT = "format"
NOT_A_WORD = "not_a_word"
NO_MARK = "no_mark"
OTHER_WORD = "other_word"
DUPLICATE = "duplicate"
TOO_MANY = "too_many"
TOO_LONG = "too_long"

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

    def __init__(self, line: int | None, code: str) -> None:
        self.line = line
        self.code = code
        super().__init__(code)


class StressDictionaryChangedError(ValueError):
    """The saved words no longer match the editor snapshot."""


def _entry_problem(word: str, marked: str) -> str | None:
    if not _WORD.fullmatch(word) or len(word) > MAX_WORD_LENGTH:
        return NOT_A_WORD
    if not _PLUS_MARK.fullmatch(marked):
        return NO_MARK
    if marked.replace("+", "").replace("ё", "е") != word.replace("ё", "е"):
        return OTHER_WORD
    return None


def _english_entry(word: str, spoken: str) -> bool:
    return (
        word.isascii()
        and word.isalpha()
        and len(word) <= MAX_WORD_LENGTH
        and valid_pronunciation(spoken)
    )


def parse_dictionary(text: str) -> dict[str, str]:
    """Read "word = w+ord" lines; StressDictionaryError at the first unusable one."""
    if len(text) > MAX_DICTIONARY_TEXT:
        raise StressDictionaryError(None, TOO_LONG)
    entries: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        word, separator, marked = (part.strip() for part in line.lower().partition("="))
        marked = _ACUTE_MARK.sub(r"+\1", marked)
        problem = None if _english_entry(word, marked) else _entry_problem(word, marked)
        if not separator:
            problem = FORMAT
        if word in entries:
            problem = DUPLICATE
        elif len(entries) == MAX_ENTRIES:
            problem = TOO_MANY
        if problem:
            raise StressDictionaryError(number, problem)
        entries[word] = marked
    return entries


def _usable_entries(settings: Mapping[str, object], key: str = _KEY) -> dict[str, str]:
    saved = settings.get(key)
    if not isinstance(saved, Mapping):
        return {}
    mapping = cast("Mapping[str, object]", saved)
    if key == _ENGLISH_KEY and len(mapping) > MAX_ENTRIES:
        return {}
    return {
        word: marked
        for word, marked in mapping.items()
        if isinstance(marked, str)
        and (
            _english_entry(word, marked)
            if key == _ENGLISH_KEY
            else _entry_problem(word, marked) is None
        )
    }


def _strict_entries(settings: Mapping[str, object]) -> dict[str, str]:
    combined: dict[str, str] = {}
    for key in (_KEY, _ENGLISH_KEY):
        saved = settings.get(key, {})
        items = _usable_entries(settings, key)
        if not isinstance(saved, Mapping) or len(items) != len(cast("Mapping[str, object]", saved)):
            message = "Invalid pronunciation dictionary"
            raise SettingsFormatError(message)
        combined.update(items)
    if len(combined) > MAX_ENTRIES:
        message = "Pronunciation dictionary is too long"
        raise SettingsFormatError(message)
    return combined


def load_dictionary(*, strict: bool = False) -> dict[str, str]:
    """Read the saved words; editing must reject malformed entries instead of dropping them."""
    settings = load_settings(current().settings_file)
    return (
        _strict_entries(settings)
        if strict
        else _usable_entries(settings) | _usable_entries(settings, _ENGLISH_KEY)
    )


def save_dictionary(entries: dict[str, str], *, previous: Mapping[str, str] | None = None) -> None:
    def write(data: dict[str, object]) -> None:
        if previous is not None:
            try:
                saved = _strict_entries(data)
            except SettingsFormatError as exc:
                raise StressDictionaryChangedError from exc
            if saved != previous:
                raise StressDictionaryChangedError
        data[_KEY] = {key: value for key, value in entries.items() if not key.isascii()}
        english = {key: value for key, value in entries.items() if key.isascii()}
        if english:
            data[_ENGLISH_KEY] = english
        else:
            data.pop(_ENGLISH_KEY, None)

    update_settings(current().settings_file, write)


def english_words() -> dict[str, str]:
    """Read only explicitly shared words, never the older Test Chat-only aliases."""
    return _usable_entries(read_settings(current().settings_file), _ENGLISH_KEY)


def replace_english(text: str, entries: Mapping[str, str]) -> str:
    if not entries:
        return text
    return _ENGLISH_TOKEN.sub(lambda m: entries.get(m.group().lower(), m.group()), text)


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


def apply_stress(text: str, voice_id: str) -> str:
    """Write the stress the way the voice understands it, or drop the marks."""
    if voice_id.startswith(_SILERO) and not voice_id.startswith(_SILERO_RUSSIAN):
        return text
    text = _PLUS_MARK.sub(rf"\1\2{ACUTE}\3", text)
    silero = voice_id.startswith(_SILERO_RUSSIAN)
    if not silero and not (custom_name(voice_id) or voice_id).startswith(_ACUTE_VOICES):
        return _ACUTE_MARK.sub(r"\1", text)
    text = _with_dictionary(text, _usable_entries(read_settings(current().settings_file)))
    return _ACUTE_MARK.sub(r"+\1", text) if silero else text
