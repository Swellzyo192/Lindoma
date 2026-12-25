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

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT, is_text_limit, text_limit
from lindoma.user_paths import UserDataPaths

# Profile-mode default via the user-data paths object; portable mode overrides
# it by re-pointing this module constant (see lindoma.cli).
SETTINGS_PATH = UserDataPaths().settings_file

DEFAULT_COOLDOWN_SECONDS = 5.0
DEFAULT_MAX_MESSAGE_AGE_S = 20.0
LINK_MODE_SKIP = "skip"
LINK_MODE_REPLACE = "replace"
LINK_REPLACEMENT = "ссылка"
SWEAR_MODE_SKIP = "skip"
SWEAR_MODE_REPLACE = "replace"
SWEAR_REPLACEMENT = "***"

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
    max_message_age_s: float = DEFAULT_MAX_MESSAGE_AGE_S
    link_mode: str = LINK_MODE_SKIP  # "skip" | "replace"
    swear_words: list[str] = field(default_factory=list)  # default empty
    swear_mode: str = SWEAR_MODE_SKIP  # "skip" | "replace"
    stream_text_limit: int = DEFAULT_TEXT_LIMIT
    test_text_limit: int = DEFAULT_TEXT_LIMIT


class FilterSettingsError(ValueError):
    """A value is out of range; ``field`` is its name in FilterSettings."""

    def __init__(self, field: str) -> None:
        self.field = field
        super().__init__(field)


# Stable codes for logs and counters -> the text of the "filtered (reason)" line.
SKIP_REASONS = {
    "no_alphanumeric": "нет букв/цифр",
    "link": "ссылка",
    "cooldown": "кулдаун",
    "blocked_word": "мат",
    "replacement_invalid": "мат",
    # SileroInputError
    "no_speech": "нечего произнести",
    "input_length": "слишком длинное сообщение",
    "expanded_length": "слишком длинное после чтения чисел",
}


@dataclass
class FilterDecision:
    """Outcome of running one message through the filters."""

    action: str  # "keep" | "skip"
    text: str  # text to enqueue (possibly replaced); "" when skipped
    reason: str  # human-readable why (for the "filtered (reason)" log)
    reason_code: str = "accepted"

    @classmethod
    def skip(cls, code: str) -> FilterDecision:
        return cls("skip", "", SKIP_REASONS[code], code)


# -- settings storage (merge; other keys preserved) -------------------------


def load_filter_settings(path: Path | None = None) -> FilterSettings:
    """Read filter settings from settings.json, falling back to defaults.

    Unknown / malformed values fall back to the documented defaults so a bad
    config never crashes the controller.
    """
    saved = read_settings(path or SETTINGS_PATH).get("filters")
    raw = cast("dict[str, Any]", saved) if isinstance(saved, dict) else {}
    settings = FilterSettings()

    try:
        cd = float(raw.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS))
        settings.cooldown_seconds = cd if cd >= 0 else DEFAULT_COOLDOWN_SECONDS
    except (TypeError, ValueError):
        pass

    try:
        age = float(raw.get("max_message_age_s", DEFAULT_MAX_MESSAGE_AGE_S))
        settings.max_message_age_s = age if age > 0 else DEFAULT_MAX_MESSAGE_AGE_S
    except (TypeError, ValueError):
        pass

    lm = str(raw.get("link_mode", LINK_MODE_SKIP)).strip().lower()
    if lm in (LINK_MODE_SKIP, LINK_MODE_REPLACE):
        settings.link_mode = lm

    sw = raw.get("swear_words", [])
    if isinstance(sw, list):
        settings.swear_words = [str(w) for w in sw if str(w).strip()]

    sm = str(raw.get("swear_mode", SWEAR_MODE_SKIP)).strip().lower()
    if sm in (SWEAR_MODE_SKIP, SWEAR_MODE_REPLACE):
        settings.swear_mode = sm

    settings.stream_text_limit = text_limit(raw.get("stream_text_limit"))
    settings.test_text_limit = text_limit(raw.get("test_text_limit"))
    return settings


def save_filter_settings(settings: FilterSettings, path: Path | None = None) -> None:
    """Persist filter settings under ``filters`` (merged; other keys preserved).

    FilterSettingsError, with the file untouched, when a value is out of range.
    """
    if not is_text_limit(settings.stream_text_limit):
        raise FilterSettingsError(field="stream_text_limit")
    if not is_text_limit(settings.test_text_limit):
        raise FilterSettingsError(field="test_text_limit")
    filters = {
        "cooldown_seconds": settings.cooldown_seconds,
        "max_message_age_s": settings.max_message_age_s,
        "link_mode": settings.link_mode,
        "swear_words": list(settings.swear_words),
        "swear_mode": settings.swear_mode,
        "stream_text_limit": settings.stream_text_limit,
        "test_text_limit": settings.test_text_limit,
    }

    def merge(data: dict[str, Any]) -> None:
        saved = data.get("filters")
        data["filters"] = {
            **(cast("dict[str, Any]", saved) if isinstance(saved, dict) else {}),
            **filters,
        }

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

    def check(self, user: str, text: str) -> FilterDecision:
        """Run ``text`` through the filters; return the decision (no state change).

        The cooldown is checked against the last *accepted* message for ``user``;
        this method does not mutate that state — call :meth:`mark_seen` when the
        message is actually enqueued.
        """
        # 1. no letters/digits — junk like "(", emoji-only, punctuation-only.
        # 2. links - skip, or replace each URL with the word "link".
        decision = self._check_shape(text)
        if decision.action == "skip":
            return decision

        # 3. per-user cooldown — ignore repeats inside the window.
        last = self._last_seen.get(user)
        if last is not None and (self._clock() - last) < self._settings.cooldown_seconds:
            return FilterDecision.skip("cooldown")

        # 4. swear — configurable word list (default empty = nothing blocked).
        return self._check_words(decision.text)

    def check_content(self, text: str) -> FilterDecision:
        """Run every filter except the cooldown, for text derived from an accepted message."""
        decision = self._check_shape(text)
        return decision if decision.action == "skip" else self._check_words(decision.text)

    def _check_shape(self, text: str) -> FilterDecision:
        if not any(ch.isalnum() for ch in text):
            return FilterDecision.skip("no_alphanumeric")
        if _URL_RE.search(text):
            if self._settings.link_mode != LINK_MODE_REPLACE:
                return FilterDecision.skip("link")
            text = _URL_RE.sub(LINK_REPLACEMENT, text)
        return FilterDecision("keep", text, "")

    def _check_words(self, text: str) -> FilterDecision:
        for word in self._settings.swear_words:
            if not word:
                continue
            pattern = re.compile(re.escape(word), re.IGNORECASE)
            if pattern.search(text):
                if self._settings.swear_mode != SWEAR_MODE_REPLACE:
                    return FilterDecision.skip("blocked_word")
                text = pattern.sub(SWEAR_REPLACEMENT, text)
        return FilterDecision("keep", text, "")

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
