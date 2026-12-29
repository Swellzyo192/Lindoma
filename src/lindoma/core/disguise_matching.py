"""Conservative whole-token matching for selected filter terms."""

from __future__ import annotations

import string
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterator

# Case-sensitive glyph pairs first, case-insensitive matching afterwards.
_LOOKALIKES = tuple(zip("aAeEcCkKoOpPxXyYBHMT", "аАеЕсСкКоОрРхХуУВНМТ", strict=True))
_TO_RU = str.maketrans(dict(_LOOKALIKES))
_TO_EN = str.maketrans({ru: en for en, ru in _LOOKALIKES})
_RU = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
_EN = frozenset(string.ascii_lowercase)
_MIN_DOTTED_LENGTH = 4
_VOWELS = frozenset("аеёиоуыэюя")


def _plain(value: str) -> str:
    value = unicodedata.normalize("NFC", value).replace("\u0301", "")
    value = "".join(char for char in value if unicodedata.category(char) != "Cf")
    return "".join(
        char
        for index, char in enumerate(value)
        if not (char == "+" and index + 1 < len(value) and value[index + 1].lower() in _VOWELS)
    )


def _is_token_char(char: str) -> bool:
    category = unicodedata.category(char)
    return char.isalnum() or char in ".+_/@:-'" or category.startswith("M") or category == "Cf"


def _tokens(text: str) -> Iterator[tuple[int, int]]:
    start = 0
    for end, char in enumerate(text):
        if not _is_token_char(char):
            if start < end:
                yield start, end
            start = end + 1
    if start < len(text):
        yield start, len(text)


def _forms(token: str) -> tuple[str, ...]:
    value = _plain(token)
    parts = value.split(".")
    dotted = len(parts) > 1
    if dotted and not all(len(part) == 1 and part.isalpha() for part in parts):
        return ()
    value = "".join(parts)
    letters = set(value.lower())
    if not letters <= _EN | _RU or (dotted and len(value) < _MIN_DOTTED_LENGTH):
        return ()
    if letters & _EN and letters & _RU:
        return value.translate(_TO_RU).lower(), value.translate(_TO_EN).lower()
    return (value.lower(),) if dotted else ()


@dataclass(frozen=True)
class TermKeys:
    manual: frozenset[str]
    presets: frozenset[str]

    def match(self, forms: tuple[str, ...]) -> str | None:
        if any(form in self.manual for form in forms):
            return "blocked_word"
        if any(form.replace("ё", "е") in self.presets for form in forms):
            return "blocked_preset"
        return None


def _word_keys(terms: tuple[str, ...]) -> frozenset[str]:
    words = (_plain(term).lower() for term in terms)
    return frozenset(
        word for word in words if len(word) > 1 and (set(word) <= _EN or set(word) <= _RU)
    )


@lru_cache(maxsize=8)
def term_keys(manual: tuple[str, ...], presets: tuple[str, ...]) -> TermKeys:
    return TermKeys(
        _word_keys(manual), frozenset(word.replace("ё", "е") for word in _word_keys(presets))
    )


class Match(NamedTuple):
    start: int
    end: int
    code: str


def masked_matches(text: str, keys: TermKeys) -> list[Match]:
    matches: list[Match] = []
    for left, right in _tokens(text):
        start, end = left, right
        # Internal separators protect handles and URLs; outer punctuation is not the word.
        while start < end and text[start] in ".'":
            start += 1
        while start < end and text[end - 1] in ".':":
            end -= 1
        code = keys.match(_forms(text[start:end]))
        if code is not None:
            matches.append(Match(start, end, code))
    return matches
