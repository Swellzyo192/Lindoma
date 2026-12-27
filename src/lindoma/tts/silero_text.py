"""Plain-text preparation for Silero. Not a moderation or SSML parser."""

from __future__ import annotations

import re
import unicodedata

from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.ru_numbers import ExpandedLengthError, expand_ru_numbers

_RUSSIAN_VOICES = ("silero_ru_", "silero_cis_ru_")
_URL = re.compile(r"(?i)(?:\b(?:https?|ftp)://|\bwww\.)[^\s<>]+")
# Markup of the Russian model, which fails on an unpaired "**" and on any "^".
_MARKUP = re.compile(r"[*^]+")
_MARKUP_BETWEEN_DIGITS = re.compile(r"(?<=\d)[*^]+(?=\d)")
_VARIATION_SELECTORS = "\ufe0e\ufe0f"

INPUT_LENGTH = "input_length"
EXPANDED_LENGTH = "expanded_length"
NO_SPEECH = "no_speech"


class SileroInputError(ValueError):
    """The text must not be spoken; ``code`` is a constant above or a word filter's code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _readable(char: str) -> str:
    category = unicodedata.category(char)
    if category == "Cf":
        return ""  # invisible: a space here would split the word the viewer sees
    symbol = category in {"So", "Sk", "Me"} and char not in "№°"
    if category.startswith("C") or symbol or char in _VARIATION_SELECTORS:
        return " "
    return char


def normalize_silero_text(text: str) -> str:
    """Drop links, emoji, markup and control characters; the result needs a new word check."""
    if len(text) > MAX_TEXT_LIMIT:
        raise SileroInputError(INPUT_LENGTH)
    text = _URL.sub(" ", unicodedata.normalize("NFC", text))
    text = _MARKUP.sub("", _MARKUP_BETWEEN_DIGITS.sub(" ", text))
    result = " ".join("".join(map(_readable, text)).split())
    if not any(char.isalnum() for char in result):
        raise SileroInputError(NO_SPEECH)
    return result


def prepare_silero_speech(text: str, voice_id: str) -> str:
    """Return the text Silero speaks: normalized, numbers as words for Russian voices."""
    clean = normalize_silero_text(text)
    if not voice_id.startswith(_RUSSIAN_VOICES):
        return clean
    try:
        return expand_ru_numbers(clean, max_length=MAX_TEXT_LIMIT)
    except ExpandedLengthError:
        raise SileroInputError(EXPANDED_LENGTH) from None
