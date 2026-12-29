"""Opt-in whole-word matching of a bounded set of common word masks."""

from __future__ import annotations

import string
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterator

_LATIN = frozenset(string.ascii_lowercase)
_RUSSIAN = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
_EXACT = dict(zip("aAeEcCkKoOpPxXyYBHMT", "аАеЕсСкКоОрРхХуУВНМТ", strict=True))
_EXACT_RU = str.maketrans(_EXACT)
_EXACT_EN = str.maketrans({ru: en for en, ru in _EXACT.items()})
_GLYPHS = {en.lower(): ru.lower() for en, ru in _EXACT.items()}
_TO_RU = str.maketrans(_GLYPHS)
_TO_EN = str.maketrans({ru: en for en, ru in _GLYPHS.items()})
_DIGITS_EN = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "$": "s", "!": "i"}
)
_DIGITS_RU = str.maketrans({"0": "о", "3": "з", "4": "ч", "6": "б"})
_DIGITS = frozenset("0134567$!")
_SEPARATORS = frozenset(".-_*")
_VOWELS = frozenset("аеёиоуыэюя")
_MIN = 4
_RU_SCRIPT = 2
_MIXED = 3
_STRETCH = 3
_MAX = 4096


@dataclass(frozen=True)
class MaskOptions:
    extended: bool
    strict: bool


class Match(NamedTuple):
    start: int
    end: int
    code: str


@dataclass(frozen=True)
class Keys:
    manual: frozenset[str]
    presets: frozenset[str]

    def match(self, forms: tuple[str, ...]) -> str | None:
        if not self.manual.isdisjoint(forms):
            return "blocked_word"
        if any(form.replace("ё", "е") in self.presets for form in forms):
            return "blocked_preset"
        return None


def _script(char: str) -> int:
    if char in _LATIN or unicodedata.name(char, "").startswith("LATIN "):
        return 1
    if char in _RUSSIAN or unicodedata.name(char, "").startswith("CYRILLIC "):
        return 2
    return 0


def _scripts(value: str) -> int:
    scripts = 0
    for char in value:
        script = _script(char)
        if script:
            scripts |= script
        elif char not in _DIGITS:
            return 0
    return scripts


def _keys(terms: tuple[str, ...]) -> frozenset[str]:
    return frozenset(
        word
        for term in terms
        if len(word := unicodedata.normalize("NFC", term.lower())) > 1
        and word.isalpha()
        and _scripts(word) in (1, 2)
    )


@lru_cache(maxsize=8)
def keys_for(manual: tuple[str, ...], presets: tuple[str, ...]) -> Keys:
    return Keys(_keys(manual), frozenset(word.replace("ё", "е") for word in _keys(presets)))


def _mapped(text: str) -> tuple[str, list[tuple[int, int]]]:
    parts: list[str] = []
    spans: list[tuple[int, int]] = []
    start = 0
    for end, char in enumerate(text, 1):
        if unicodedata.category(char) == "Cf":
            continue
        if parts and unicodedata.category(char).startswith("M"):
            merged = unicodedata.normalize("NFC", parts[-1] + char)
            # Ignore explicit Russian stress, not the acute in Latin words.
            if char != "\u0301" or _script(parts[-1].lower()[0]) != _RU_SCRIPT:
                parts[-1] = merged
            spans[-1] = (spans[-1][0], end)
        else:
            parts.append(char)
            spans.append((start, end))
        start = end
    normalized = "".join(parts)
    if len(normalized) == len(spans):
        return normalized, spans
    # NFC can retain combining marks; map every resulting character.
    return normalized, [span for part, span in zip(parts, spans, strict=True) for _ in part]


def _token_char(char: str, *, extended: bool) -> bool:
    return (
        char.isalnum()
        or char in ".+_/@:-'"
        or unicodedata.category(char).startswith("M")
        or (extended and char in "*$!")
    )


def _tokens(text: str, *, extended: bool) -> Iterator[tuple[int, int]]:
    start = 0
    for end, char in enumerate(text):
        if not _token_char(char, extended=extended):
            if start < end:
                yield start, end
            start = end + 1
    if start < len(text):
        yield start, len(text)


def _unstress(word: str) -> str:
    return "".join(
        char
        for i, char in enumerate(word)
        if not (char == "+" and i + 1 < len(word) and word[i + 1] in _VOWELS)
    )


def _collapse(word: str, options: MaskOptions) -> str:
    separators = _SEPARATORS if options.extended else frozenset(".")
    chunks: list[str] = []
    start = 0
    for end, char in enumerate(word):
        if char in separators:
            chunks.append(word[start:end])
            start = end + 1
    chunks.append(word[start:])
    if not all(chunks) or ("." in word and any(len(chunk) != 1 for chunk in chunks)):
        return ""
    return "".join(chunks)


def _runs(word: str) -> Iterator[tuple[str, int]]:
    start = 0
    for end in range(1, len(word) + 1):
        if end == len(word) or word[end] != word[start]:
            yield word[start], end - start
            start = end


def _stretched(word: str) -> tuple[str, ...]:
    runs = tuple(_runs(word))
    if not any(count >= _STRETCH for _, count in runs):
        return (word,)
    return (
        word,
        "".join(char * (1 if count >= _STRETCH else count) for char, count in runs),
        "".join(char * min(count, 2) for char, count in runs),
    )


def _forms(word: str, options: MaskOptions) -> tuple[str, ...]:
    word = _unstress(word.lower())
    value = _collapse(word, options)
    if len(value) < _MIN:
        return ()
    scripts = _scripts(value)
    if scripts != _MIXED and not options.strict and value == word and not options.extended:
        return ()
    digits = not _DIGITS.isdisjoint(value)
    if not scripts or (digits and not options.extended):
        return ()
    forms: list[str] = []
    if scripts & 1 or options.strict:
        english = (
            value.translate(_TO_EN).translate(_DIGITS_EN) if digits else value.translate(_TO_EN)
        )
        forms.extend(_stretched(english) if options.extended else (english,))
    if scripts & 2 or options.strict:
        russian = (
            value.translate(_TO_RU).translate(_DIGITS_RU) if digits else value.translate(_TO_RU)
        )
        forms.extend(_stretched(russian) if options.extended else (russian,))
    return tuple(form for form in forms if len(form) >= _MIN)


def _trim(text: str, left: int, right: int, options: MaskOptions) -> tuple[int, int]:
    punctuation = ".!*:" if options.extended else (".:" if options.strict else ".")
    word = text[left:right]
    start = left + len(word) - len(word.lstrip(punctuation))
    end = left + len(word.rstrip(punctuation + ":"))
    if start + 1 < end and text[start] == text[end - 1] == "'":
        return start + 1, end - 1
    return start, end


def _groups(text: str, options: MaskOptions) -> Iterator[tuple[int, int, str]]:
    group: list[str] = []
    first = last = 0
    for start, end in _tokens(text, extended=options.extended):
        left, right = _trim(text, start, end, options)
        word = text[left:right]
        if len(word) == 1 and (word.isalpha() or word in _DIGITS):
            if group and not all(char in " \t" for char in text[last:left]):
                yield first, last, "".join(group)
                group.clear()
            first = first if group else left
            last = right
            group.append(word)
        else:
            if group:
                yield first, last, "".join(group)
                group.clear()
            yield left, right, word
    if group:
        yield first, last, "".join(group)


def _candidates(text: str, options: MaskOptions) -> Iterator[tuple[int, int, str]]:
    if options.extended:
        yield from _groups(text, options)
    else:
        for start, end in _tokens(text, extended=False):
            left, right = _trim(text, start, end, options)
            yield left, right, text[left:right]


def _candidate_forms(word: str, literal: str, options: MaskOptions) -> tuple[str, ...]:
    # Short terms allow only literal mixed-script lookalikes, not collapsed or stretched masks.
    if 1 < len(literal) < _MIN and literal.isalpha() and _scripts(literal) == _MIXED:
        return literal.translate(_EXACT_RU).lower(), literal.translate(_EXACT_EN).lower()
    return _forms(word, options)


def masked_matches(text: str, keys: Keys, options: MaskOptions) -> list[Match]:
    if len(text) > _MAX or (not keys.manual and not keys.presets):
        return []
    plain, spans = _mapped(text)
    result: list[Match] = []
    for left, right, word in _candidates(plain, options):
        code = keys.match(_candidate_forms(word, plain[left:right], options))
        if code and left < right:
            result.append(Match(spans[left][0], spans[right - 1][1], code))
    return result
