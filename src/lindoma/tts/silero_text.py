"""Plain-text preparation for Silero. Not a moderation or SSML parser."""

from __future__ import annotations

import re
import unicodedata

from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.ru_numbers import ExpandedLengthError, expand_ru_numbers

_RUSSIAN_VOICES = ("silero_ru_", "silero_cis_ru_")
_URL = re.compile(r"(?i)(?:\b(?:https?|ftp)://|\bwww\.)[^\s<>]+")
# The Russian model fails on an unpaired "**" and on any "^".
_MARKUP = re.compile(r"[*^]+")
_MARKUP_BETWEEN_DIGITS = re.compile(r"(?<=\d)[*^]+(?=\d)")
_VARIATION_SELECTORS = "\ufe0e\ufe0f"

# The models read other letters only next to "а-я" or a letter the CIS model turns into it;
# "ё" does not count.
_CYRILLIC = "а-я"
_NATIVE_LETTERS = {
    "silero_cis_aze_": "abdefijklmnopqrstuvxzçış",
    "silero_cis_hye_": "ա-և",
    "silero_cis_kat_": "ა-ქღშ-ხჯ-ჳჵ",
    "silero_cis_uzb_": "abdefgijklmnoprstuvxyz",
}

INPUT_LENGTH = "input_length"
EXPANDED_LENGTH = "expanded_length"
NO_SPEECH = "no_speech"
UNREADABLE = "unreadable"


class SileroInputError(ValueError):
    """The text must not be spoken; ``code`` is a constant above or a word filter's code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _readable(char: str) -> str:
    category = unicodedata.category(char)
    if category == "Cf":
        return ""  # A space would split the word the viewer sees.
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


def _can_read(text: str, voice_id: str) -> bool:
    language = voice_id.rpartition("_")[0] + "_"
    letters = _CYRILLIC + _NATIVE_LETTERS.get(language, "")
    return re.search(f"[{letters}]", text.lower()) is not None


def prepare_silero_speech(text: str, voice_id: str) -> str:
    """Return the text Silero speaks: normalized, numbers as words for Russian voices."""
    text = normalize_silero_text(text)
    if voice_id.startswith(_RUSSIAN_VOICES):
        try:
            text = expand_ru_numbers(text, max_length=MAX_TEXT_LIMIT)
        except ExpandedLengthError:
            raise SileroInputError(EXPANDED_LENGTH) from None
        if not _can_read(text, voice_id):
            # Without other letters the models fail on "ё" at the normal speed.
            text = text.replace("ё", "йо").replace("Ё", "Йо")[:MAX_TEXT_LIMIT]
    if not _can_read(text, voice_id):
        raise SileroInputError(UNREADABLE)
    return text
