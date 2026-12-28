"""Pronounce approved English locally with the same Russian Silero voice."""

from __future__ import annotations

import unicodedata
from itertools import groupby
from typing import TYPE_CHECKING

from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.english_lexicon import load_lexicon
from lindoma.tts.english_sounds import ALIASES, COMMON, LETTER_NAMES, PHONES
from lindoma.tts.silero_text import EXPANDED_LENGTH, INPUT_LENGTH, SileroInputError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from lindoma.core.english_aliases import AliasBook
    from lindoma.tts.english_lexicon import Lexicon

PROTECTED_INPUT = "english_protected_input"
_CYRILLIC = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
_MAX_SPELL = 8
_MIN_TLD = 2
_MAX_TLD = 63
_UNKNOWN = "неизвестное слово"


def _word_char(char: str) -> bool:
    return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")


def _word_end(text: str, pos: int) -> int:
    while pos < len(text):
        if _word_char(text[pos]) or (
            text[pos] in "'’-" and pos + 1 < len(text) and _word_char(text[pos + 1])
        ):
            pos += 1
        else:
            break
    return pos


def _spans(text: str) -> Iterator[tuple[int, int]]:
    pos = 0
    while pos < len(text):
        start = pos
        if text[pos] in "@#'’" and pos + 1 < len(text) and _word_char(text[pos + 1]):
            pos += 1
        if not _word_char(text[pos]):
            pos += 1
            continue
        pos = _word_end(text, pos)
        yield start, pos


def _domain(labels: list[str]) -> bool:
    suffix = labels[-1]
    recognized_shape = (suffix.isascii() and suffix.isalpha()) or suffix.casefold() in {"рф", "рус"}
    return (
        len(labels) > 1 and _MIN_TLD <= len(suffix) <= _MAX_TLD and recognized_shape and all(labels)
    )


def _unsafe_format(text: str, pos: int) -> bool:
    if unicodedata.category(text[pos]) != "Cf":
        return False
    if text[pos] != "\u200d" or not 0 < pos < len(text) - 1:
        return True
    left = pos - 1
    if left and text[left] in "\ufe0e\ufe0f":
        left -= 1
    return any(unicodedata.category(text[i]) not in {"So", "Sk"} for i in (left, pos + 1))


def reject_residual_address(text: str) -> None:
    """Refuse leftover address-shaped input before a length limit can split it."""
    view = unicodedata.normalize("NFKC", text).replace("。", ".").replace("｡", ".")
    if "://" in view or any(_unsafe_format(text, pos) for pos in range(len(text))):
        raise SileroInputError(PROTECTED_INPUT)
    for pos, char in enumerate(view):
        if char == "@" and pos and (view[pos - 1].isalnum() or view[pos - 1] in "_+-.'%"):
            raise SileroInputError(PROTECTED_INPUT)
    for word, chars in groupby(view, key=lambda c: c.isalnum() or c in ".-"):
        if word and _domain("".join(chars).strip(".").split(".")):
            raise SileroInputError(PROTECTED_INPUT)


def _known(word: str, lexicon: Lexicon) -> str | None:
    special = ALIASES.get(word) or COMMON.get(word.lower())
    if special:
        return special
    variants = lexicon.variants(word)
    if variants:
        return "".join("э" if p == "AH0" else PHONES[p.rstrip("012")] for p in variants[0].split())
    return None


def _unknown(word: str) -> str:
    if len(word) <= _MAX_SPELL and word.isascii() and word.isalpha():
        return " ".join(LETTER_NAMES[c] for c in word.upper())
    return _UNKNOWN


def _camel_parts(word: str) -> Iterator[str]:
    start = 0
    for i in range(1, len(word)):
        if word[i].isupper() and (
            word[i - 1].islower() or (i + 1 < len(word) and word[i + 1].islower())
        ):
            yield word[start:i]
            start = i
    yield word[start:]


def _english(word: str, lexicon: Lexicon) -> str:
    known = _known(word, lexicon)
    if known is not None:
        return known
    components = tuple(_camel_parts(word)) if word.isalpha() else ()
    if len(components) > 1:
        return " ".join(_known(part, lexicon) or _unknown(part) for part in components)
    return _unknown(word)


def _piece(word: str, lexicon: Lexicon) -> str:
    stripped = word.lstrip("'")
    if stripped and stripped.isascii() and all(piece.isalpha() for piece in stripped.split("'")):
        return _english(word, lexicon)
    if all(c.lower() in _CYRILLIC or unicodedata.category(c).startswith("M") for c in word):
        return word
    numbers = ("".join(chars) for digits, chars in groupby(word, key=str.isdecimal) if digits)
    return " ".join((_UNKNOWN, *numbers))


def _token(raw: str, lexicon: Lexicon) -> str:
    prefix = raw[:1] if raw.startswith(("@", "#")) else ""
    word = raw[len(prefix) :].replace("’", "'")
    if not any(c.isalpha() and c.lower() not in _CYRILLIC for c in word):
        return raw
    special = ALIASES.get(word) or COMMON.get(word.lower())
    if special:
        return prefix + special
    parts: list[str] = []
    for separator, chars in groupby(word, key=lambda c: c in "-_0123456789"):
        section = "".join(chars)
        parts.append(section.replace("_", " ") if separator else _piece(section, lexicon))
    return prefix + " ".join(parts)


def render(text: str, aliases: AliasBook | None = None) -> str:
    if len(text) > MAX_TEXT_LIMIT:
        raise SileroInputError(INPUT_LENGTH)
    reject_residual_address(text)
    text = unicodedata.normalize("NFC", text)
    lexicon = load_lexicon()
    parts: list[str] = []
    previous = 0
    spans = tuple(_spans(text))
    index = 0
    while index < len(spans):
        start, end = spans[index]
        match = aliases.match(text, spans, index) if aliases else None
        if match is not None:
            spoken, index = match
            end = spans[index - 1][1]
        else:
            spoken = _token(text[start:end], lexicon)
            index += 1
        parts.extend((text[previous:start], spoken))
        previous = end
    result = "".join(parts) + text[previous:]
    if len(result) > MAX_TEXT_LIMIT:
        raise SileroInputError(EXPANDED_LENGTH)
    return result
