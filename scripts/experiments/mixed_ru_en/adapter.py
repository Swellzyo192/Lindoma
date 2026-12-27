"""Opt-in RU/EN pronunciation experiment. Not installed or called by the app."""
from __future__ import annotations

import hashlib
import re
import struct
import unicodedata as ud
from dataclasses import dataclass
from pathlib import Path

from lindoma.core.message_filters import MessageFilter
from lindoma.tts.silero_text import prepare_silero_speech

ASSET = Path(__file__).with_name("cmudict-v1.bin")
ASSET_SIZE = 4012417
ASSET_SHA256 = "595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8"
KEY_COUNT = 126052
VOICES = frozenset("silero_ru_" + v for v in ("aidar", "baya", "kseniya", "xenia", "eugene"))
PHONES = dict(pair.split(":") for pair in (
    "AA:а AE:э AH:а AO:о AW:ау AY:ай B:б CH:ч D:д DH:з EH:э ER:ёр EY:эй F:ф G:г HH:х "
    "IH:и IY:и JH:дж K:к L:л M:м N:н NG:нг OW:оу OY:ой P:п R:р S:с SH:ш T:т "
    "TH:с UH:у UW:у V:в W:у Y:й Z:з ZH:ж"
).split())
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
# The standalone experiment refuses suspected addresses; production must reuse
# the platform's link handling policy and check before AND after rewriting.
_PROTECTED = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]{0,15}://|\bwww\.|[\w.+-]+@[\w.-]+"
                        r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,63}\b|\b[\w-]+\.(?:рф|рус)\b)")
_TOKEN = re.compile(r"[@#]?[\w]+(?:['’-][\w]+)*|['’][a-zA-Z]+", re.UNICODE)
_ASCII = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*|'+[A-Za-z]+")
_RU = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")


class MixedInputError(ValueError):
    pass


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
        self.data = data
        self.payload = 8 + KEY_COUNT * 4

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


@dataclass(frozen=True)
class Adapted:
    text: str
    dictionary: int = 0
    aliases: int = 0
    unknown: int = 0


def adapt(text: str, voice: str, lexicon: Lexicon | None, *, enabled: bool = False) -> Adapted:
    """Transform pre-approved text, retaining punctuation, RU, and numbers.

    The caller must run authoritative moderation again after existing Silero
    text/number preparation, including any replacement or retry.
    """
    if not enabled or voice not in VOICES:
        return Adapted(text)
    if len(text) > 1000:
        raise MixedInputError("input_length")
    text = ud.normalize("NFC", text)
    if _PROTECTED.search(text):
        raise MixedInputError("protected_input")
    if any(ud.category(c) == "Cf" for c in text):
        raise MixedInputError("format_control")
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

    def token(match: re.Match[str]) -> str:
        nonlocal aliases, unknown
        raw = match.group()
        word = raw.removeprefix("@").removeprefix("#").replace("’", "'")
        prefix = raw[:1] if raw.startswith(("@", "#")) else ""
        if not any(c.isalpha() and c not in _RU for c in word):
            return raw
        if word in ALIASES or word.lower() in COMMON:
            aliases += 1
            return prefix + (ALIASES[word] if word in ALIASES else COMMON[word.lower()])
        # A token containing non-ASCII letters (e.g. a confusable or another
        # script) is not English. Never drop it or rewrite only its Latin bits.
        if not word.isascii():
            unknown += 1
            digits = " ".join(re.findall(r"\d+", word))
            return prefix + "неизвестное слово" + (" " + digits if digits else "")
        if _ASCII.fullmatch(word):
            return prefix + english(word)
        pieces = re.split(r"([-_0-9]+)", word)
        rendered = []
        for piece in pieces:
            if not piece:
                continue
            if _ASCII.fullmatch(piece):
                rendered.append(english(piece))
            elif re.fullmatch(r"[-_0-9]+", piece):
                rendered.append(piece.replace("_", " "))
            else:
                unknown += 1
                rendered.append("неизвестное слово")
        # Separate letters from attached numeric identifiers prior to the
        # existing Russian number normalizer.
        return prefix + " ".join(rendered)

    result = _TOKEN.sub(token, text)
    if len(result) > 1000:
        raise MixedInputError("expanded_length")
    return Adapted(result, dictionary, aliases, unknown)


def checked_speech(text: str, voice: str, lexicon: Lexicon | None, policy: MessageFilter,
                   *, enabled: bool = False, platform: str | None = None) -> str:
    """Standalone acceptance seam, not a new production filtering entry point."""
    if not enabled or voice not in VOICES:
        return policy.checked_silero_text(text, voice, platform=platform)[0]
    if len(text) > 4096:
        raise MixedInputError("input_length")
    decision = policy.check_content(text, platform=platform)
    if decision.action == "skip":
        raise MixedInputError("moderated")

    def prepare(value: str) -> str:
        return prepare_silero_speech(adapt(value, voice, lexicon, enabled=True).text, voice)

    spoken = prepare(decision.text)
    checked = policy.check_content(spoken, platform=platform)
    if checked.action == "skip":
        raise MixedInputError("moderated")
    if checked.text != spoken:
        spoken = prepare(checked.text)
    final = policy.check_content(spoken, platform=platform)
    if final.action == "skip" or final.text != spoken:
        raise MixedInputError("moderated")
    return spoken
