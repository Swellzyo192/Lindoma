"""Chat-message hygiene filters.

Filters run in the controller BEFORE a message is enqueued, so junk and spam
never reach the TTS queue. All settings live in ``~/.config/lindoma/settings.json``
under the ``filters`` key (merged; other keys are preserved).

Filters, applied in order:

1. **no-alphanumeric** - skip messages with no letters/digits (``(``, emoji-only,
   punctuation-only).
2. **links** - skip (default) or replace each URL with the word ``link``.
3. **per-user cooldown** - skip repeat messages from the same user that arrive
   within the cooldown window (default 5 s). The window is measured from the
   last *accepted* message, so ignored repeats do not push it forward.
4. **swear** - the user's word list and the enabled presets of the chat platform
   (both empty by default); skip or replace each hit with the user's phrase.

Everything is headless and injectable: :class:`MessageFilter` takes a ``clock``
callable (default ``time.monotonic``) so tests drive the cooldown with a fake
clock, and settings can be loaded from / saved to an explicit path.
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache
from heapq import merge
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import unquote

from idna import IDNAError, uts46_remap

from lindoma.core.filter_presets import PRESET_IDS, allow_stress, preset_pattern
from lindoma.core.language import tr
from lindoma.core.settings_store import (
    SettingsFormatError,
    load_settings,
    read_settings,
    update_settings,
)
from lindoma.core.text_limits import (
    DEFAULT_TEXT_LIMIT,
    MAX_TEXT_LIMIT,
    is_text_limit,
    text_limit,
)
from lindoma.user_paths import UserDataPaths

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from tldextract import TLDExtract

# Portable mode re-points this constant (see lindoma.cli).
SETTINGS_PATH = UserDataPaths().settings_file

DEFAULT_COOLDOWN_SECONDS = 5.0
DEFAULT_MAX_MESSAGE_AGE_S = 20.0
LINK_MODE_SKIP = "skip"
LINK_MODE_REPLACE = "replace"
LINK_REPLACEMENT = "ссылка"
SWEAR_MODE_SKIP = "skip"
SWEAR_MODE_REPLACE = "replace"
SWEAR_REPLACEMENT = "***"
MAX_FILTER_SECONDS = 3600.0
MAX_SWEAR_WORDS = 1000
MAX_SWEAR_WORD_LENGTH = 100
MAX_REPLACEMENT_LENGTH = 80
_BAD_FORMAT = "Неверный формат фильтров чата в файле настроек."

_BARE_TLDS = frozenset(
    {
        "com",
        "net",
        "org",
        "info",
        "biz",
        "ru",
        "su",
        "рф",
        "рус",
        "ua",
        "by",
        "kz",
        "uk",
        "de",
        "eu",
        "tv",
        "gg",
        "cc",
        "xyz",
        "top",
        "app",
        "site",
        "online",
        "shop",
        "store",
        "casino",
        "bet",
    }
)
_FILE_EXTENSIONS = frozenset({"py", "md", "rs", "sh"})
_NOT_LINKS = frozenset({"asp.net", "ado.net", "vb.net"})
_AROUND_WORD = "()[]{}<>«»\"'.,!?;:…"
_HOST = re.compile(r"(?<![\w-])([\w-]+(?:\.[\w-]+)+)(?::\d+)?(/(?=\S))?")
_GLYPH_PAIRS = tuple(zip("aAeEcCkKoOpPxXyYBHMT", "аАеЕсСкКоОрРхХуУВНМТ", strict=True))
_TO_CYRILLIC = str.maketrans(dict(_GLYPH_PAIRS))
_TO_LATIN = str.maketrans({cyrillic: latin for latin, cyrillic in _GLYPH_PAIRS})
_CYRILLIC = re.compile("[А-Яа-яЁё]")
_LATIN = re.compile("[a-zA-Z]")
_WORD = re.compile(r"[\w+]+")
_BETWEEN_WORDS = re.compile(r"([\s,]+)")


@dataclass
class FilterSettings:
    """Tunable message-hygiene settings (all under ``filters`` in settings.json)."""

    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    # 0 keeps messages of any age.
    max_message_age_s: float = DEFAULT_MAX_MESSAGE_AGE_S
    link_mode: str = LINK_MODE_SKIP
    swear_words: list[str] = field(default_factory=list)
    swear_mode: str = SWEAR_MODE_SKIP
    swear_replacement: str = SWEAR_REPLACEMENT
    preset_ids: list[str] = field(default_factory=list)
    stream_text_limit: int = DEFAULT_TEXT_LIMIT
    test_text_limit: int = DEFAULT_TEXT_LIMIT
    announce_author: bool = False


class FilterSettingsError(ValueError):
    """A value is out of range; ``field`` is its name in FilterSettings."""

    def __init__(self, field: str) -> None:
        self.field = field
        super().__init__(field)


SKIP_REASONS = {
    "no_alphanumeric": ("нет букв/цифр", "no letters or digits"),
    "link": ("ссылка", "a link"),
    "cooldown": ("кулдаун", "the viewer writes too often"),
    "focus_filtered": ("не мне", "not addressed to me"),
    "blocked_word": ("мат", "a blocked word"),
    "blocked_preset": ("словарь платформы", "a word from a preset"),
    "replacement_invalid": ("недопустимая замена", "the replacement phrase cannot be used"),
    "no_speech": ("нечего произнести", "nothing to say"),
    "unreadable": ("нет букв, которые читает этот голос", "no letters that this voice reads"),
    "input_length": ("слишком длинное сообщение", "the message is too long"),
    "expanded_length": (
        "слишком длинное после чтения чисел",
        "too long after the numbers are spelled out",
    ),
}


def skip_reason(code: str) -> str:
    return tr(*SKIP_REASONS[code])


@dataclass
class FilterDecision:
    """Outcome of running one message through the filters."""

    action: str
    text: str
    reason: str
    reason_code: str = "accepted"

    @classmethod
    def skip(cls, code: str) -> FilterDecision:
        return cls("skip", "", skip_reason(code), code)


@lru_cache(maxsize=1)
def _suffix_list() -> TLDExtract:
    import tldextract

    # The bundled list only: no download and no cache on disk.
    return tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


def _is_address(host: str, slash: str) -> bool:
    if host in _NOT_LINKS:
        return False
    if not _BARE_TLDS.isdisjoint(host.split(".")[1:]):
        return True
    ending = _suffix_list()(host).suffix.rpartition(".")[2] if slash else ""
    return bool(ending) and ending not in _FILE_EXTENSIONS


def _address_char(char: str) -> str:
    if char.isascii():
        return char
    try:
        return uts46_remap(char, std3_rules=False)
    except IDNAError:
        # Keep the chat's dot and at-sign disguises even if IDNA rejects that character.
        sign = unicodedata.normalize("NFKC", char)
        return sign if sign in (".", "@") else char


def _is_link(word: str) -> bool:
    raw = _without_disguise(word).lower()
    if _address_with_stress(raw):
        return True
    decoded = unquote(raw)
    if not decoded.isascii():
        decoded = _without_disguise("".join(map(_address_char, decoded)))
    return decoded != raw and _address_with_stress(decoded.lower())


def _address_with_stress(word: str) -> bool:
    # "+" is a stress mark inside a word, but it can also follow an address.
    return _has_address(word) or ("+" in word and _has_address(word.replace("+", "")))


def _has_address(word: str) -> bool:
    if any(start in word for start in ("http://", "https://", "www.")):
        return True
    name, _, domain = word.rpartition("@")
    if name and "." in domain.strip("."):
        return True
    return any(_is_address(host, slash) for host, slash in _HOST.findall(word))


def is_link_word(word: str) -> bool:
    """Check a surrounding-punctuation-delimited word with the chat's address filter."""
    return _is_link(word.strip(_AROUND_WORD))


def _hide_links(text: str) -> str:
    words = _BETWEEN_WORDS.split(text)
    for index, word in enumerate(words):
        link = word.strip(_AROUND_WORD)
        if _is_link(link):
            words[index] = word.replace(link, LINK_REPLACEMENT)
    return "".join(words)


def _without_disguise(text: str) -> str:
    """Compose letters and drop stress marks and invisible characters."""
    composed = unicodedata.normalize("NFC", text).replace("\u0301", "")
    return "".join(char for char in composed if unicodedata.category(char) != "Cf")


@lru_cache(maxsize=8)
def _words_pattern(words: tuple[str, ...]) -> re.Pattern[str] | None:
    """Match complete entries of the user's list, the longest first."""
    plain = [_without_disguise(word) for word in words]
    longest_first = sorted((word for word in plain if word), key=len, reverse=True)
    if not longest_first:
        return None
    patterns = "|".join(allow_stress(re.escape(word)) for word in longest_first)
    # A Silero stress mark inside a word is not a boundary: вол+окно, мат+ематика.
    vowel = "[аеёиоуыэюя]"
    left = rf"(?<!\w)(?!(?<=[а-яё]\+){vowel})"
    right = rf"(?!\w|(?<=[а-яё])\+{vowel})"
    return re.compile(f"{left}(?:{patterns}){right}", re.IGNORECASE)


def _word_patterns(settings: FilterSettings, platform: str | None) -> dict[str, re.Pattern[str]]:
    """Return the active word patterns by the reason code of a hit."""
    patterns = {
        "blocked_word": _words_pattern(tuple(settings.swear_words)),
        "blocked_preset": preset_pattern(tuple(settings.preset_ids), platform),
    }
    return {code: pattern for code, pattern in patterns.items() if pattern}


def _word_views(text: str) -> tuple[str, ...]:
    """Translate mixed-script words for comparison only. Every index still points into text."""
    if not _LATIN.search(text) or not _CYRILLIC.search(text):
        return (text,)

    def translate(word: re.Match[str], table: dict[int, str]) -> str:
        value = word[0]
        return value.translate(table) if _LATIN.search(value) and _CYRILLIC.search(value) else value

    ru = _WORD.sub(lambda word: translate(word, _TO_CYRILLIC), text)
    en = _WORD.sub(lambda word: translate(word, _TO_LATIN), text)
    return tuple(dict.fromkeys((text, ru, en)))


def _matches(pattern: re.Pattern[str], views: tuple[str, ...]) -> Iterator[re.Match[str]]:
    results = (pattern.finditer(view) for view in views)
    end = 0
    for hit in merge(*results, key=lambda hit: (hit.start(), -hit.end())):
        if hit.start() >= end:
            yield hit
            end = hit.end()


def _replace_words(text: str, pattern: re.Pattern[str], phrase: str) -> str:
    pieces: list[str] = []
    end = 0
    for hit in _matches(pattern, _word_views(text)):
        pieces.extend((text[end : hit.start()], phrase))
        end = hit.end()
    return "".join((*pieces, text[end:]))


def _first_hit(text: str, patterns: dict[str, re.Pattern[str]]) -> str | None:
    if not patterns:
        return None
    views = _word_views(text)
    return next(
        (code for code, pattern in patterns.items() if next(_matches(pattern, views), None)), None
    )


def _seconds(value: object, default: float) -> float:
    if not isinstance(value, (int, float, str)):
        return default
    try:
        seconds = float(value)
    except (ValueError, OverflowError):
        return default
    if not math.isfinite(seconds) or seconds < 0:
        return default
    return min(seconds, MAX_FILTER_SECONDS)


def _is_word(word: str) -> bool:
    return bool(word.strip()) and len(word) <= MAX_SWEAR_WORD_LENGTH


def _saved_filters(path: Path) -> tuple[dict[str, Any], bool]:
    profile = load_settings(path)
    filters = profile.get("filters", {})
    if not isinstance(filters, dict):
        raise SettingsFormatError(_BAD_FORMAT)
    return cast("dict[str, Any]", filters), profile.get("author_speech") == "change"


def _rules(filters: dict[str, Any], key: str) -> list[object]:
    """Return the saved list. A damaged one must not turn into "nothing is blocked"."""
    rules = filters.get(key, [])
    if not isinstance(rules, list):
        raise SettingsFormatError(_BAD_FORMAT)
    return cast("list[object]", rules)


def _is_phrase(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    return len(value) <= MAX_REPLACEMENT_LENGTH and value.isprintable()


def load_filter_settings(path: Path | None = None) -> FilterSettings:
    """Read filter settings from settings.json; OSError when the rules are unreadable.

    Other unknown or malformed values fall back to the documented defaults.
    """
    raw, announce_author = _saved_filters(path or SETTINGS_PATH)
    settings = FilterSettings(announce_author=announce_author)

    settings.cooldown_seconds = _seconds(raw.get("cooldown_seconds"), DEFAULT_COOLDOWN_SECONDS)
    settings.max_message_age_s = _seconds(raw.get("max_message_age_s"), DEFAULT_MAX_MESSAGE_AGE_S)

    lm = str(raw.get("link_mode", LINK_MODE_SKIP)).strip().lower()
    if lm in (LINK_MODE_SKIP, LINK_MODE_REPLACE):
        settings.link_mode = lm

    settings.swear_words = [str(word) for word in _rules(raw, "swear_words") if str(word).strip()]
    preset_ids = _rules(raw, "preset_ids")
    settings.preset_ids = [known for known in PRESET_IDS if known in preset_ids]
    # An unusable phrase becomes empty, and an empty phrase hides the whole message.
    phrase = raw.get("swear_replacement", SWEAR_REPLACEMENT)
    settings.swear_replacement = phrase if _is_phrase(phrase) else ""

    sm = str(raw.get("swear_mode", SWEAR_MODE_SKIP)).strip().lower()
    if sm in (SWEAR_MODE_SKIP, SWEAR_MODE_REPLACE):
        settings.swear_mode = sm

    settings.stream_text_limit = text_limit(raw.get("stream_text_limit"))
    settings.test_text_limit = text_limit(raw.get("test_text_limit"))
    return settings


def _phrase_is_filtered(settings: FilterSettings) -> bool:
    phrase = _without_disguise(settings.swear_replacement)
    platforms = ("twitch", "youtube")
    return any(_first_hit(phrase, _word_patterns(settings, platform)) for platform in platforms)


def _invalid_field(settings: FilterSettings) -> str | None:
    words = settings.swear_words
    replacing = settings.swear_mode == SWEAR_MODE_REPLACE
    valid = {
        "cooldown_seconds": 0 <= settings.cooldown_seconds <= MAX_FILTER_SECONDS,
        "max_message_age_s": 0 <= settings.max_message_age_s <= MAX_FILTER_SECONDS,
        "swear_words": len(words) <= MAX_SWEAR_WORDS and all(map(_is_word, words)),
        "preset_ids": set(settings.preset_ids) <= set(PRESET_IDS),
        "swear_replacement": _is_phrase(settings.swear_replacement)
        and not (replacing and _phrase_is_filtered(settings)),
        "stream_text_limit": is_text_limit(settings.stream_text_limit),
        "test_text_limit": is_text_limit(settings.test_text_limit),
    }
    return next((name for name, ok in valid.items() if not ok), None)


def save_filter_settings(settings: FilterSettings, path: Path | None = None) -> None:
    """Persist filter settings under ``filters`` (merged; other keys preserved).

    FilterSettingsError, with the file untouched, when a value is out of range.
    """
    invalid = _invalid_field(settings)
    if invalid:
        raise FilterSettingsError(invalid)
    filters = {
        "cooldown_seconds": settings.cooldown_seconds,
        "max_message_age_s": settings.max_message_age_s,
        "link_mode": settings.link_mode,
        "swear_words": list(settings.swear_words),
        "swear_mode": settings.swear_mode,
        "swear_replacement": settings.swear_replacement,
        "preset_ids": list(settings.preset_ids),
        "stream_text_limit": settings.stream_text_limit,
        "test_text_limit": settings.test_text_limit,
    }

    def merge(data: dict[str, Any]) -> None:
        data["author_speech"] = "change" if settings.announce_author else "never"
        saved = data.get("filters")
        data["filters"] = {
            **(cast("dict[str, Any]", saved) if isinstance(saved, dict) else {}),
            **filters,
        }

    update_settings(path or SETTINGS_PATH, merge)


class MessageFilter:
    """Stateful per-run message filter (owns the per-user cooldown clock).

    :param settings: explicit settings; when ``None`` they are loaded from
        ``path`` (or the default settings.json).
    :param clock: monotonic-style clock callable; defaults to ``time.monotonic``.
        Tests inject a fake clock to drive the cooldown deterministically.
    :param platform: "twitch" or "youtube"; selects the presets that apply.
    """

    def __init__(
        self,
        settings: FilterSettings | None = None,
        clock: Callable[[], float] | None = None,
        path: Path | None = None,
        platform: str | None = None,
    ) -> None:
        self._settings = settings if settings is not None else load_filter_settings(path)
        self._clock = clock if clock is not None else time.monotonic
        self._platform = platform
        self._last_seen: dict[str, float] = {}

    @property
    def settings(self) -> FilterSettings:
        return self._settings

    def without_replacements(self) -> MessageFilter:
        """Check generated speech without letting it introduce replacement phrases."""
        strict = replace(self._settings, link_mode=LINK_MODE_SKIP, swear_mode=SWEAR_MODE_SKIP)
        return MessageFilter(strict, platform=self._platform)

    def check(self, user: str, text: str) -> FilterDecision:
        """Run ``text`` through the filters; return the decision (no state change).

        The cooldown is checked against the last *accepted* message for ``user``;
        this method does not mutate that state — call :meth:`mark_seen` when the
        message is actually enqueued.
        """
        decision = self._check_shape(text)
        if decision.action == "skip":
            return decision

        last = self._last_seen.get(user)
        if last is not None and (self._clock() - last) < self._settings.cooldown_seconds:
            return FilterDecision.skip("cooldown")

        return self._check_words(decision.text)

    def check_content(self, text: str) -> FilterDecision:
        """Run every filter except the cooldown, for text derived from an accepted message."""
        decision = self._check_shape(text)
        return decision if decision.action == "skip" else self._check_words(decision.text)

    def _check_shape(self, text: str) -> FilterDecision:
        # Not isalnum(): engines are silent on "①" and "²" or fail on them.
        if not any(ch.isalpha() or ch.isdecimal() for ch in text):
            return FilterDecision.skip("no_alphanumeric")
        hidden = _hide_links(text)
        if hidden != text and self._settings.link_mode != LINK_MODE_REPLACE:
            return FilterDecision.skip("link")
        return FilterDecision("keep", hidden, "")

    def _check_words(self, text: str) -> FilterDecision:
        patterns = _word_patterns(self._settings, self._platform)
        plain = _without_disguise(text)
        code = _first_hit(plain, patterns)
        if code is None:
            return FilterDecision("keep", text, "")
        if self._settings.swear_mode != SWEAR_MODE_REPLACE:
            return FilterDecision.skip(code)
        phrase = self._settings.swear_replacement
        for pattern in patterns.values():
            plain = _replace_words(plain, pattern, phrase)
        plain = plain[:MAX_TEXT_LIMIT]
        # The phrase, its neighbours or the cut can form a blocked word or a link again.
        if not phrase or _first_hit(plain, patterns) or _hide_links(plain) != plain:
            return FilterDecision.skip("replacement_invalid")
        return FilterDecision("keep", plain, "")

    def mark_seen(self, user: str) -> None:
        """Record that ``user``'s message was accepted now (starts the cooldown)."""
        self._last_seen[user] = self._clock()


def load_synthesis_timeout_s(path: Path | None = None) -> float:
    """Top-level ``synthesis_timeout_s`` from settings.json (default 10 s)."""
    default = 10.0  # Same as runtime.DEFAULT_SYNTHESIS_TIMEOUT_S.
    raw = read_settings(path or SETTINGS_PATH).get("synthesis_timeout_s")
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default
