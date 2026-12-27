"""Bounded whole-token disguises on the filter's normalized text."""

from __future__ import annotations

import string
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterator

# Case-sensitive glyph pairs first, case-insensitive matching afterwards.
_LOOKALIKES = tuple(zip("aAeEcCkKoOpPxXyYBHMT", "аАеЕсСкКоОрРхХуУВНМТ", strict=True))
_TO_RU = str.maketrans(dict(_LOOKALIKES))
_TO_EN = str.maketrans({ru: en for en, ru in _LOOKALIKES})
_RU = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
_EN = frozenset(string.ascii_lowercase)
_MIN_LENGTH = 4
# V1: uppercase glyph equivalences are folded consistently for opt-in modes.
_BIDI = dict(zip("abcehkmoptxy", "авсенкмортху", strict=True))
_EN_TO_RU = str.maketrans(_BIDI)
_RU_TO_EN = str.maketrans({ru: en for en, ru in _BIDI.items()})
_BIDI_LATIN = frozenset(_BIDI)
_BIDI_RU = frozenset(_BIDI.values())
_LEET_EN = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "$": "s", "!": "i"})
_LEET_RU = str.maketrans({"0": "о", "3": "з", "4": "ч", "6": "б"})
_SEPARATORS = frozenset(".-_*")
_LEET = frozenset("0134567$!")


def _is_token_char(char: str) -> bool:
    if char.isalnum() or char in ".+_/@:-'":
        return True
    if char.isascii():
        return False
    category = unicodedata.category(char)
    return category.startswith("M") or category == "Cf"


def _tokens(text: str, *, extended: bool = False) -> Iterator[tuple[int, int]]:
    start = 0
    for end, char in enumerate(text):
        if not _is_token_char(char) and not (extended and char in "*$!"):
            if start < end:
                yield start, end
            start = end + 1
    if start < len(text):
        yield start, len(text)


def _forms(token: str) -> tuple[str, ...]:
    if len(token) < _MIN_LENGTH or ("." not in token and token.isascii()):
        return ()
    parts = token.split(".")
    dotted = len(parts) > 1
    if dotted and not all(len(part) == 1 and part.isalpha() for part in parts):
        return ()
    value = "".join(parts)
    letters = set(value.lower())
    if len(value) < _MIN_LENGTH or not letters <= _EN | _RU:
        return ()
    if letters & _EN and letters & _RU:
        return value.translate(_TO_RU).lower(), value.translate(_TO_EN).lower()
    return (value.lower(),) if dotted else ()


def _script(char: str) -> int:
    if len(char) != 1:
        return 0
    if char in _EN:
        return 1
    if char in _RU:
        return 2
    if char.isalpha():
        name = unicodedata.name(char, "")
        if name.startswith("LATIN "):
            return 1
        if name.startswith("CYRILLIC "):
            return 2
    return 0


def _letter_scripts(value: str) -> int:
    scripts = 0
    for char in value:
        if char in _LEET:
            continue
        script = _script(char)
        if not script:
            return 0
        scripts |= script
    return scripts


def _single_script_word(word: str) -> bool:
    script = _letter_scripts(word)
    return script in (1, 2) and all(c not in _LEET for c in word)


def _separated_value(token: str) -> tuple[str, bool]:
    if not any(c in _SEPARATORS for c in token):
        return token, False
    chunks: list[str] = []
    start = 0
    for pos, char in enumerate(token):
        if char in _SEPARATORS:
            if pos == start:
                return "", False
            chunks.append(token[start:pos])
            start = pos + 1
    if start == len(token):
        return "", False
    chunks.append(token[start:])
    # Dots can be domains. Keep the original fully dotted single-character rule.
    if "." in token and any(len(part) != 1 for part in chunks):
        return "", False
    return "".join(chunks), True


def _has_stretch(value: str) -> bool:
    return any(value[i - 2] == value[i - 1] == value[i] for i in range(2, len(value)))


def _stretch_forms(value: str) -> tuple[str, ...]:
    if not _has_stretch(value):
        return (value,)
    single: list[str] = []
    double: list[str] = []
    start = 0
    while start < len(value):
        end = start + 1
        while end < len(value) and value[end] == value[start]:
            end += 1
        length = end - start
        single.append(value[start] * (1 if length >= 3 else length))
        double.append(value[start] * min(length, 2))
        start = end
    return value, "".join(single), "".join(double)


def _extra_forms(token: str, *, extended: bool, strict: bool,
                 spaced: bool = False) -> tuple[str, ...]:
    value = token.lower()
    if len(value) < _MIN_LENGTH:
        return ()
    if not spaced and value.isalpha():
        letters = set(value)
        pure = value.isascii() or letters <= _RU
        if pure and (not extended or not _has_stretch(value)):
            if not strict or not (letters <= _BIDI_LATIN or letters <= _BIDI_RU):
                return ()
    separated = spaced
    if extended and not spaced:
        value, separated = _separated_value(value)
    if len(value) < _MIN_LENGTH:
        return ()
    scripts = _letter_scripts(value)
    if not scripts or (not extended and any(ch in _LEET for ch in value)):
        return ()
    digit = extended and any(ch in _LEET for ch in value)
    if scripts != 3 and not strict and not (separated or digit or (extended and _has_stretch(value))):
        return ()
    forms: list[str] = []
    if scripts & 1 or strict:
        english = value.translate(_RU_TO_EN)
        if digit:
            english = english.translate(_LEET_EN)
        forms.extend(_stretch_forms(english) if extended else (english,))
    if scripts & 2 or strict:
        russian = value.translate(_EN_TO_RU)
        if digit:
            russian = russian.translate(_LEET_RU)
        forms.extend(_stretch_forms(russian) if extended else (russian,))
    return tuple(forms)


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


def _word_keys(terms: tuple[str, ...], *, expanded: bool = False) -> frozenset[str]:
    words = (term.lower() for term in terms)
    return frozenset(
        word
        for word in words
        if len(word) >= _MIN_LENGTH and (_single_script_word(word) if expanded else (set(word) <= _EN or set(word) <= _RU))
    )


def term_keys(manual: tuple[str, ...], presets: tuple[str, ...], *, expanded: bool = False) -> TermKeys:
    return TermKeys(
        _word_keys(manual, expanded=expanded),
        frozenset(word.replace("ё", "е") for word in _word_keys(presets, expanded=expanded))
    )


class Match(NamedTuple):
    start: int
    end: int
    code: str


def masked_matches(text: str, keys: TermKeys, *, extended: bool = False,
                   strict: bool = False) -> list[Match]:
    if not keys.manual and not keys.presets:
        return []
    matches: list[Match] = []
    group: list[str] = []
    group_start = group_end = 0

    def flush_group() -> None:
        if len(group) >= _MIN_LENGTH:
            forms = _extra_forms("".join(group), extended=True, strict=strict, spaced=True)
            code = keys.match(forms)
            if code is not None:
                matches.append(Match(group_start, group_end, code))
        group.clear()

    for left, right in _tokens(text, extended=extended):
        start, end = left, right
        # Keep sentence-ending punctuation outside the replacement.
        trim = ".!*:" if extended else (".:" if strict else ".")
        while start < end and text[start] in trim:
            start += 1
        while start < end and text[end - 1] in trim:
            end -= 1
        token = text[start:end]
        forms = _forms(token)
        code = keys.match(forms) if forms else None
        if code is None and (extended or strict):
            # Plain ASCII fully dotted words already use the same key in basic mode.
            if not (forms and not strict and "." in token and token.isascii()
                    and token.replace(".", "").isalpha()
                    and not _has_stretch(token.replace(".", "").lower())):
                extra = _extra_forms(token, extended=extended, strict=strict)
                code = keys.match(extra) if extra else None
        if code is not None:
            matches.append(Match(start, end, code))
        if extended:
            if len(token) == 1 and (_script(token.lower()) or token in _LEET):
                if group and not all(c in " \t" for c in text[group_end:start]):
                    flush_group()
                if not group:
                    group_start = start
                group.append(token)
                group_end = end
            else:
                flush_group()
    if extended:
        flush_group()
    return matches
