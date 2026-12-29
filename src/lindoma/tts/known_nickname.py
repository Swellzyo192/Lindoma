"""Conservative local pronunciation of an already validated author name."""

from __future__ import annotations

from itertools import groupby

from lindoma.tts.english_lexicon import load_lexicon
from lindoma.tts.english_sounds import ALIASES, COMMON
from lindoma.tts.mixed_ru_en import render

_RUSSIAN = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")


def pronounce(name: str) -> str | None:
    if any(not char.isalpha() and char not in " 0123456789_-" for char in name):
        return None
    lexicon = load_lexicon()
    for letters, chars in groupby(name, key=str.isalpha):
        if not letters:
            continue
        word = "".join(chars)
        if all(char.lower() in _RUSSIAN for char in word):
            continue
        if not word.isascii():
            return None
        if word not in ALIASES and word.lower() not in COMMON and not lexicon.variants(word):
            return None
    return render(name)
