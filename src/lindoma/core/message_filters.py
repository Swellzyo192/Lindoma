"""Chat-message hygiene filters (step A2).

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
4. **swear** - configurable word list (default empty = nothing blocked);
   skip or replace each hit with ``***``.

Everything is headless and injectable: :class:`MessageFilter` takes a ``clock``
callable (default ``time.monotonic``) so tests drive the cooldown with a fake
clock, and settings can be loaded from / saved to an explicit path.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from lindoma.core.filter_presets import enabled_ids, match_spans
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT, text_limit
from lindoma.user_paths import UserDataPaths

# Profile-mode default via the user-data paths object; portable mode overrides
# it by re-pointing this module constant (see lindoma.cli).
SETTINGS_PATH = UserDataPaths().settings_file

DEFAULT_COOLDOWN_SECONDS = 5.0
DEFAULT_MAX_MESSAGE_AGE_S = 20.0
MAX_FILTER_SECONDS = 3600.0
MAX_FILTER_WORDS = 128
MAX_FILTER_WORD_LENGTH = 64
LINK_MODE_SKIP = "skip"
LINK_MODE_REPLACE = "replace"
LINK_REPLACEMENT = "ссылка"
SWEAR_MODE_SKIP = "skip"
SWEAR_MODE_REPLACE = "replace"
SWEAR_REPLACEMENT = "***"
MAX_REPLACEMENT_LENGTH = 80
_MAX_REPLACED_MESSAGE = 4096

# Endings that are recognised without a path.
_BARE_TLDS = (
    "com|net|org|info|biz|ru|su|рф|рус|ua|by|kz|uk|de|eu|tv|gg|cc|xyz|top|app|"
    "site|online|shop|store|casino|bet"
)
# Endings that are also everyday words or parts of project names ("gg.win",
# "socket.io") only count when a path follows.
_PATH_TLDS = (
    "io|me|be|gl|ly|to|co|ai|im|gd|la|us|fr|it|es|pl|cz|nl|cn|jp|br|tr|am|ge|kg|uz|"
    "win|live|link|club|fun|pro|dev|page|space|website|world|today|vip|games|game|media|"
    "news|blog|cloud|life|team|chat|stream|video|wiki|москва|онлайн|сайт"
)
# A URL: http(s)://..., www...., or a domain with a known ending. A match never
# starts after "word.", which keeps long dotted text linear.
_URL_RE = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|(?<![\w-])(?<!\w\.)(?!(?:asp|ado|vb)\.net(?![\w.-]))(?:[\w-]+\.)+"
    rf"(?:(?:{_BARE_TLDS})(?![\w-])(?::\d+)?(?:[/?#]\S*)?"
    rf"|(?:{_PATH_TLDS})(?::\d+)?/\S+)",
    re.IGNORECASE,
)


@dataclass
class FilterSettings:
    """Tunable message-hygiene settings (all under ``filters`` in settings.json)."""

    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    # Stale-skip policy: a message older than this on dequeue is dropped
    # (reason=stale) instead of synthesized, so the streamer hears FRESH chat.
    # Zero explicitly disables age expiry (the bounded queue limit still applies).
    max_message_age_s: float = DEFAULT_MAX_MESSAGE_AGE_S
    link_mode: str = LINK_MODE_SKIP  # "skip" | "replace"
    swear_words: list[str] = field(default_factory=list)  # default empty
    swear_mode: str = SWEAR_MODE_SKIP  # "skip" | "replace"
    preset_ids: list[str] = field(default_factory=list)  # independently enabled by chat platform
    swear_replacement: str = SWEAR_REPLACEMENT
    stream_text_limit: int = DEFAULT_TEXT_LIMIT
    test_text_limit: int = DEFAULT_TEXT_LIMIT


@dataclass
class FilterDecision:
    """Outcome of running one message through the filters."""

    action: str  # "keep" | "skip"
    text: str  # text to enqueue (possibly replaced); "" when skipped
    reason: str  # human-readable why (for the "filtered (reason)" log)
    _reason_code: str | None = None

    @property
    def reason_code(self) -> str:
        """Stable bounded diagnostic category, independent of UI translation."""
        if self._reason_code is not None:
            return self._reason_code
        return {
            "нет букв/цифр": "no_alphanumeric",
            "ссылка": "link",
            "кулдаун": "cooldown",
            "словарь платформы": "blocked_preset",
            "мат": "blocked_word",
        }.get(self.reason, "filter" if self.action == "skip" else "accepted")


# -- settings storage (merge; other keys preserved) -------------------------


def _manual_spans(text, words):
    # Literal case-insensitive substrings, including overlapping occurrences.
    for word in words[:MAX_FILTER_WORDS]:
        if isinstance(word, str) and 0 < len(word) <= MAX_FILTER_WORD_LENGTH:
            pattern = re.compile(r"(?=(" + re.escape(word) + r"))", re.IGNORECASE)
            yield from (match.span(1) for match in pattern.finditer(text))


def _valid_phrase(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_REPLACEMENT_LENGTH
        and value.isprintable()
        and bool(value.strip())
    )


def validate_replacement(settings):
    phrase = settings.swear_replacement
    if not _valid_phrase(phrase):
        raise ValueError("Invalid replacement phrase")
    phrase = phrase.strip()
    if settings.swear_mode == SWEAR_MODE_REPLACE and (
        next(_manual_spans(phrase, settings.swear_words), None) is not None
        or any(
            next(match_spans(phrase, settings.preset_ids, p), None) is not None
            for p in ("twitch", "youtube")
        )
    ):
        raise ValueError("Replacement phrase matches an enabled filter")
    return phrase


def load_filter_settings(path: Path | None = None) -> FilterSettings:
    """Read filter settings from settings.json, falling back to defaults.

    Unknown / malformed values fall back to the documented defaults so a bad
    config never crashes the controller.
    """
    raw = read_settings(path or SETTINGS_PATH).get("filters", {})
    if not isinstance(raw, dict):
        raw = {}
    settings = FilterSettings()

    def number(key, default, minimum):
        value = raw.get(key, default)
        if isinstance(value, bool):
            return default
        try:
            n = float(value)
        except (ValueError, TypeError, OverflowError):
            return default
        return n if math.isfinite(n) and minimum <= n <= MAX_FILTER_SECONDS else default

    settings.cooldown_seconds = number("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS, 0)
    age = number("max_message_age_s", DEFAULT_MAX_MESSAGE_AGE_S, 0)
    # 0 is a valid explicit value (0.5.2a ZIP-line contract, roundtrip test);
    # non-finite and out-of-range fall back via number(). The main-line
    # zero-fallback pin is a known conflicting upstream test.
    settings.max_message_age_s = age

    settings.stream_text_limit = text_limit(raw.get("stream_text_limit"))
    settings.test_text_limit = text_limit(raw.get("test_text_limit"))

    lm = str(raw.get("link_mode", LINK_MODE_SKIP)).strip().lower()
    if lm in (LINK_MODE_SKIP, LINK_MODE_REPLACE):
        settings.link_mode = lm

    settings.preset_ids = list(enabled_ids(raw.get("preset_ids")))
    sw = raw.get("swear_words", [])
    if isinstance(sw, list):
        settings.swear_words = [
            w.strip()
            for w in sw[:MAX_FILTER_WORDS]
            if isinstance(w, str)
            and 0 < len(w.strip()) <= MAX_FILTER_WORD_LENGTH
            and w.strip().isprintable()
        ]

    sm = str(raw.get("swear_mode", SWEAR_MODE_SKIP)).strip().lower()
    if sm in (SWEAR_MODE_SKIP, SWEAR_MODE_REPLACE):
        settings.swear_mode = sm

    phrase = raw.get("swear_replacement", SWEAR_REPLACEMENT)
    # Malformed explicit values are never silently sent to speech. Empty is a
    # fail-closed marker; the user can repair the phrase in Settings.
    settings.swear_replacement = phrase.strip() if _valid_phrase(phrase) else ""
    return settings


def save_filter_settings(settings: FilterSettings, path: Path | None = None) -> None:
    """Persist filter settings under ``filters`` (merged; other keys preserved)."""
    words = settings.swear_words
    if (
        not isinstance(words, list)
        or len(words) > MAX_FILTER_WORDS
        or any(
            not isinstance(w, str)
            or not w.strip()
            or len(w) > MAX_FILTER_WORD_LENGTH
            or not w.isprintable()
            for w in words
        )
    ):
        raise ValueError("Invalid manual filter list")
    for limit in (settings.stream_text_limit, settings.test_text_limit):
        if type(limit) is not int or limit != text_limit(limit):
            raise ValueError("Invalid text limit")
    filters = {
        "stream_text_limit": settings.stream_text_limit,
        "test_text_limit": settings.test_text_limit,
        "cooldown_seconds": settings.cooldown_seconds,
        "max_message_age_s": settings.max_message_age_s,
        "link_mode": settings.link_mode,
        "swear_words": list(settings.swear_words),
        "swear_mode": settings.swear_mode,
        "preset_ids": list(enabled_ids(settings.preset_ids)),
        "swear_replacement": validate_replacement(settings),
    }

    def merge(data):
        existing = data.get("filters")
        data["filters"] = {**(existing if isinstance(existing, dict) else {}), **filters}

    update_settings(path or SETTINGS_PATH, merge)


# -- the filter --------------------------------------------------------------


class MessageFilter:
    """Stateful per-run message filter (owns the per-user cooldown clock).

    :param settings: explicit settings; when ``None`` they are loaded from
        ``path`` (or the default settings.json).
    :param clock: monotonic-style clock callable; defaults to ``time.monotonic``.
        Tests inject a fake clock to drive the cooldown deterministically.
    """

    def __init__(
        self,
        settings: FilterSettings | None = None,
        clock: Callable[[], float] | None = None,
        path: Path | None = None,
    ):
        self._settings = settings if settings is not None else load_filter_settings(path)
        self._clock = clock if clock is not None else time.monotonic
        self._last_seen: dict[str, float] = {}

    @property
    def settings(self) -> FilterSettings:
        return self._settings

    def check(self, user: str, text: str, *, platform: str | None = None) -> FilterDecision:
        """Run ``text`` through the filters; return the decision (no state change).

        The cooldown is checked against the last *accepted* message for ``user``;
        this method does not mutate that state — call :meth:`mark_seen` when the
        message is actually enqueued.
        """
        s = self._settings

        # 1. no letters/digits — junk like "(", emoji-only, punctuation-only.
        if not any(ch.isalnum() for ch in text):
            return FilterDecision("skip", "", "нет букв/цифр")

        # 2. links - skip, or replace each URL with the word "link".
        if _URL_RE.search(text):
            if s.link_mode == LINK_MODE_REPLACE:
                text = _URL_RE.sub(LINK_REPLACEMENT, text)
            else:
                return FilterDecision("skip", "", "ссылка")

        # 3. per-user cooldown — ignore repeats inside the window.
        now = self._clock()
        last = self._last_seen.get(user)
        if last is not None and (now - last) < s.cooldown_seconds:
            return FilterDecision("skip", "", "кулдаун")

        # Match the original text, then insert the user's phrase as plain data.
        # Neither the source word nor arbitrary regex replacement syntax is spoken.
        preset_hits = match_spans(text, s.preset_ids, platform)
        manual_hits = _manual_spans(text, s.swear_words)
        if s.swear_mode != SWEAR_MODE_REPLACE:
            if next(preset_hits, None) is not None:
                return FilterDecision("skip", "", "словарь платформы")
            if next(manual_hits, None) is not None:
                return FilterDecision("skip", "", "мат")
            return FilterDecision("keep", text, "")
        hits = list(preset_hits)
        reason = "словарь платформы" if hits else "мат"
        hits.extend(manual_hits)
        if not hits:
            return FilterDecision("keep", text, "")
        try:
            replacement = validate_replacement(s)
        except ValueError:
            return FilterDecision("skip", "", reason, "replacement_invalid")
        merged = []
        for left, right in sorted(hits):
            if merged and left < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
            else:
                merged.append((left, right))
        if len(text) + sum(len(replacement) - (r - l) for l, r in merged) > _MAX_REPLACED_MESSAGE:
            return FilterDecision("skip", "", reason, "replacement_invalid")
        parts, start = [], 0
        for left, right in merged:
            parts.extend((text[start:left], replacement))
            start = right
        output = "".join(parts) + text[start:]
        # Adjacent untouched words may form a newly blocked phrase with the
        # replacement. Do not iterate replacements or fall back to the original.
        if (
            next(_manual_spans(output, s.swear_words), None) is not None
            or next(match_spans(output, s.preset_ids, platform), None) is not None
        ):
            return FilterDecision("skip", "", reason, "replacement_invalid")
        return FilterDecision("keep", output, "")

    def mark_seen(self, user: str) -> None:
        """Record that ``user``'s message was accepted now (starts the cooldown)."""
        self._last_seen[user] = self._clock()


def load_synthesis_timeout_s(path: Path | None = None) -> float:
    """D4: top-level ``synthesis_timeout_s`` from settings.json (default 10 s)."""
    default = 10.0  # keep in sync with runtime.DEFAULT_SYNTHESIS_TIMEOUT_S
    raw = read_settings(path or SETTINGS_PATH).get("synthesis_timeout_s")
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default
