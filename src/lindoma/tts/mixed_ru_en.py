"""Bounded local Russian-accented English preparation for Silero v5.6."""
from __future__ import annotations

import hashlib
import struct
import unicodedata as ud
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from lindoma.core.email_spans import email_spans
from lindoma.core.message_filters import FilteredSynthesis, MessageFilter
from lindoma.core.text_limits import MAX_RAW_CHAT, MAX_TEXT_LIMIT
from lindoma.tts.silero_text import prepare_silero_speech

ASSET = Path(__file__).with_name("assets") / "cmudict-v1.bin"
ASSET_SIZE = 4012417
ASSET_SHA256 = "595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8"
KEY_COUNT = 126052
VOICES = frozenset("silero_ru_" + v for v in ("aidar", "baya", "kseniya", "xenia", "eugene"))
PHONES: dict[str, str] = {
    "AA": "а", "AE": "э", "AH": "а", "AO": "о", "AW": "ау", "AY": "ай",
    "B": "б", "CH": "ч", "D": "д", "DH": "з", "EH": "э", "ER": "ёр",
    "EY": "эй", "F": "ф", "G": "г", "HH": "х", "IH": "и", "IY": "и",
    "JH": "дж", "K": "к", "L": "л", "M": "м", "N": "н", "NG": "нг",
    "OW": "оу", "OY": "ой", "P": "п", "R": "р", "S": "с", "SH": "ш",
    "T": "т", "TH": "с", "UH": "у", "UW": "у", "V": "в", "W": "у",
    "Y": "й", "Z": "з", "ZH": "ж",
}
LETTER_NAMES = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    ("эй", "би", "си", "ди", "и", "эф", "джи", "эйч", "ай", "джей", "кей", "эл",
     "эм", "эн", "оу", "пи", "кью", "ар", "эс", "ти", "ю", "ви", "дабл ю", "экс", "уай", "зэд"),
    strict=True))
ALIASES = {
    "GG": "джи джи", "FPS": "эф пи эс", "AFK": "эй эф кей", "BRB": "би ар би", "LUL": "лул",
    "OBS": "о би эс", "GPU": "джи пи ю", "CPU": "си пи ю", "RAM": "рэм", "RTX": "эр ти экс",
    "USB": "ю эс би", "US": "ю эс", "CS2": "си эс два", "xD": "икс ди",
}
COMMON = {
    "hello": "хэлоу", "coffee": "кофи", "game": "гейм", "next": "некст", "nice": "найс",
    "twitch": "твич", "youtube": "ютуб", "discord": "дискорд", "steam": "стим",
    "pogchamp": "погчамп", "windows": "виндоус", "wi-fi": "вай фай", "stream": "стрим",
    "thank": "сэнк", "you": "ю", "through": "тру", "though": "зоу", "enough": "инаф",
    "queue": "кью", "world": "уорлд", "fox": "фокс",
}
_RU = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")


class MixedInputError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class Lexicon:
    """Fixed hash-validated byte table; no cache, parsing or external processes per lookup."""

    def __init__(self, path: Path = ASSET) -> None:
        try:
            with path.open("rb") as fh:
                data = fh.read(ASSET_SIZE + 1)
        except OSError:
            raise MixedInputError("lexicon_unavailable") from None
        if len(data) != ASSET_SIZE or hashlib.sha256(data).hexdigest() != ASSET_SHA256:
            raise MixedInputError("lexicon_invalid")
        if data[:4] != b"CMU1" or struct.unpack_from("<I", data, 4)[0] != KEY_COUNT:
            raise MixedInputError("lexicon_invalid")
        self.data: bytes = data
        self.payload: int = 8 + KEY_COUNT * 4

    def variants(self, word: str) -> tuple[str, ...]:
        if not word.isascii() or len(word) > 64:
            return ()
        key = word.lower().encode("ascii")
        lo, hi = 0, KEY_COUNT
        while lo < hi:
            mid = (lo + hi) // 2
            start = self.payload + struct.unpack_from("<I", self.data, 8 + mid * 4)[0]
            tab = self.data.index(b"\t", start)
            found = self.data[start:tab]
            if found < key:
                lo = mid + 1
            elif found > key:
                hi = mid
            else:
                end = self.data.index(b"\n", tab)
                return tuple(self.data[tab + 1:end].decode("ascii").split("|"))
        return ()


@lru_cache(maxsize=1)
def load_lexicon() -> Lexicon:
    return Lexicon()


@dataclass(frozen=True)
class Adapted:
    text: str
    dictionary: int = 0
    aliases: int = 0
    unknown: int = 0


def _word_char(char: str) -> bool:
    return char.isalnum() or char == "_" or ud.category(char).startswith("M")


def _ascii_word(word: str) -> bool:
    stripped = word.lstrip("'")
    return bool(stripped and stripped.isascii() and all(part.isalpha() for part in stripped.split("'")))


def _spans(text: str) -> Iterator[tuple[int, int]]:
    pos = 0
    while pos < len(text):
        start = pos
        if text[pos] in "@#'’" and pos + 1 < len(text) and _word_char(text[pos + 1]):
            pos += 1
        if not _word_char(text[pos]):
            pos += 1
            continue
        while pos < len(text):
            if _word_char(text[pos]):
                pos += 1
            elif text[pos] in "'’-" and pos + 1 < len(text) and _word_char(text[pos + 1]):
                pos += 1
            else:
                break
        yield start, pos


def _segments(word: str) -> Iterator[tuple[str, bool]]:
    start = 0
    while start < len(word):
        separator = word[start] in "-_0123456789"
        end = start + 1
        while end < len(word) and (word[end] in "-_0123456789") == separator:
            end += 1
        yield word[start:end], separator
        start = end


def _digit_groups(word: str) -> Iterator[str]:
    start = 0
    while start < len(word):
        if not word[start].isdecimal():
            start += 1
            continue
        end = start + 1
        while end < len(word) and word[end].isdecimal():
            end += 1
        yield word[start:end]
        start = end


def _possible_domain(text: str) -> bool:
    # Refuse residual dotted address-like tokens instead of spelling unrecognized URLs.
    pos = 0
    while pos < len(text):
        start = pos
        while pos < len(text) and (text[pos].isalnum() or text[pos] in ".-"):
            pos += 1
        labels = text[start:pos].strip(".").split(".")
        tld = labels[-1]
        if (len(labels) >= 2 and 2 <= len(tld) <= 63
                and ((tld.isascii() and tld.isalpha()) or tld.casefold() in {"рф", "рус"})
                and all(label and all(c.isalnum() or c == "-" for c in label) for label in labels)):
            return True
        if pos == start:
            pos += 1
    return False


def _validate_source(text: str) -> None:
    if len(text) > MAX_TEXT_LIMIT:
        raise MixedInputError("input_length")
    if any(ud.category(c) == "Cf" for c in text):
        raise MixedInputError("format_control")
    address_view = ud.normalize("NFKC", text).replace("。", ".").replace("｡", ".")
    if "://" in address_view or next(email_spans(address_view), None) is not None or _possible_domain(address_view):
        raise MixedInputError("protected_input")


def adapt(text: str, voice: str, lexicon: Lexicon | None, *, enabled: bool = False) -> Adapted:
    """Transform pre-approved text, retaining punctuation, RU, and numbers.

    The caller must run authoritative moderation again after existing Silero
    text/number preparation, including any replacement or retry.
    """
    if not enabled or voice not in VOICES:
        return Adapted(text)
    _validate_source(text)
    text = ud.normalize("NFC", text)
    if lexicon is None:
        raise MixedInputError("lexicon_unavailable")
    dictionary = aliases = unknown = 0

    def english(word: str) -> str:
        nonlocal dictionary, aliases, unknown
        alias = ALIASES.get(word) or COMMON.get(word.lower())
        if alias is not None:
            aliases += 1
            return alias
        variants = lexicon.variants(word)
        if variants:
            # Source order is retained. Primary pronunciation is a deterministic
            # provisional default, not a claim of context-aware disambiguation.
            dictionary += 1
            return "".join("э" if p == "AH0" else PHONES[p.rstrip("012")] for p in variants[0].split())
        unknown += 1
        if len(word) <= 8 and word.isascii() and word.isalpha():
            return " ".join(LETTER_NAMES[c] for c in word.upper())
        return "неизвестное слово"

    def token(raw: str) -> str:
        nonlocal aliases, unknown
        word = raw.removeprefix("@").removeprefix("#").replace("’", "'")
        prefix = raw[:1] if raw.startswith(("@", "#")) else ""
        if not any(c.isalpha() and c not in _RU for c in word):
            return raw
        if word in ALIASES or word.lower() in COMMON:
            aliases += 1
            return prefix + (ALIASES[word] if word in ALIASES else COMMON[word.lower()])
        if _ascii_word(word):
            return prefix + english(word)
        rendered: list[str] = []
        for piece, separator in _segments(word):
            if separator:
                rendered.append(piece.replace("_", " "))
            elif _ascii_word(piece):
                rendered.append(english(piece))
            elif all(c in _RU or ud.category(c).startswith("M") for c in piece):
                rendered.append(piece)
            else:
                # An inseparably mixed or unsupported-script token is not English.
                unknown += 1
                digits = " ".join(_digit_groups(piece))
                rendered.append("неизвестное слово" + (" " + digits if digits else ""))
        # Separate letters from attached numeric identifiers prior to the
        # existing Russian number normalizer.
        return prefix + " ".join(rendered)

    parts: list[str] = []
    previous = 0
    for start, end in _spans(text):
        parts.extend((text[previous:start], token(text[start:end])))
        previous = end
    result = "".join(parts) + text[previous:]
    if len(result) > MAX_TEXT_LIMIT:
        raise MixedInputError("expanded_length")
    return Adapted(result, dictionary, aliases, unknown)


def prepare_approved(text: str, voice: str, policy: MessageFilter, *,
                     platform: str | None, lexicon: Lexicon | None = None) -> tuple[str, bool]:
    """Adapt approved speech through the same exact final moderation as Silero."""
    if voice not in VOICES:
        return policy.checked_silero_text(text, voice, platform=platform)
    _validate_source(text)
    resource = lexicon if lexicon is not None else load_lexicon()

    def prepare(value: str, selected: str) -> str:
        return prepare_silero_speech(adapt(value, selected, resource, enabled=True).text, selected)

    return policy.checked_silero_text(text, voice, platform=platform, prepare=prepare)


def checked_speech(text: str, voice: str, lexicon: Lexicon | None, policy: MessageFilter,
                   *, enabled: bool = False, platform: str | None = None) -> str:
    """Acceptance seam for original synthetic input; use the shared preparation."""
    if not enabled or voice not in VOICES:
        return policy.checked_silero_text(text, voice, platform=platform)[0]
    if len(text) > MAX_RAW_CHAT:
        raise MixedInputError("input_length")
    decision = policy.check_content(text, platform=platform)
    if decision.action == "skip":
        raise MixedInputError("moderated")
    try:
        return prepare_approved(decision.text, voice, policy, platform=platform, lexicon=lexicon)[0]
    except FilteredSynthesis:
        raise MixedInputError("moderated") from None
