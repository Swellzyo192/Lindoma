"""Word stress in Russian speech: marks in messages and the user's dictionary.

A mark is "+" before the stressed vowel or an acute after it: "прив+ет", "приве́т".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import cast

from lindoma.core.community_voices import custom_name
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
        problem = _entry_problem(word, marked) if separator else FORMAT
        if word in entries:
            problem = DUPLICATE
        elif len(entries) == MAX_ENTRIES:
            problem = TOO_MANY
        if problem:
            raise StressDictionaryError(number, problem)
        entries[word] = marked
    return entries


def _usable_entries(settings: Mapping[str, object]) -> dict[str, str]:
    saved = settings.get(_KEY)
    if not isinstance(saved, Mapping):
        return {}
    return {
        word: marked
        for word, marked in cast("Mapping[str, object]", saved).items()
        if isinstance(marked, str) and _entry_problem(word, marked) is None
    }


def _strict_entries(settings: Mapping[str, object]) -> dict[str, str]:
    saved = settings.get(_KEY, {})
    entries = _usable_entries(settings)
    if not isinstance(saved, Mapping):
        message = "Invalid stress dictionary"
        raise SettingsFormatError(message)
    if len(entries) != len(cast("Mapping[str, object]", saved)) or len(entries) > MAX_ENTRIES:
        message = "Invalid stress dictionary"
        raise SettingsFormatError(message)
    return entries


def load_dictionary(*, strict: bool = False) -> dict[str, str]:
    """Read the saved words; editing must reject malformed entries instead of dropping them."""
    settings = load_settings(current().settings_file)
    return _strict_entries(settings) if strict else _usable_entries(settings)


def save_dictionary(entries: dict[str, str], *, previous: Mapping[str, str] | None = None) -> None:
    def write(data: dict[str, object]) -> None:
        if previous is not None:
            try:
                saved = _strict_entries(data)
            except SettingsFormatError as exc:
                raise StressDictionaryChangedError from exc
            if saved != previous:
                raise StressDictionaryChangedError
        data[_KEY] = entries

    update_settings(current().settings_file, write)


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
