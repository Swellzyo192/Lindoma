"""Chat-message hygiene filters (step A2).

Filters run in the controller BEFORE a message is enqueued, so junk and spam
never reach the TTS queue. All settings live in ``~/.config/lindoma/settings.json``
under the ``filters`` key (merged; other keys are preserved).

Filters, applied in order:

1. **no-alphanumeric** - skip messages with no letters/digits (``(``, emoji-only,
   punctuation-only).
2. **links and email** - skip (default) or replace each whole URL/address with a neutral word.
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
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
from pathlib import Path
from typing import SupportsFloat, SupportsIndex, TypeGuard, cast

from lindoma.core import filter_presets
from lindoma.core.disguise_matching import TermKeys, masked_matches, term_keys
from lindoma.core.email_spans import email_spans
from lindoma.core.filter_presets import TEST_CHAT_SCOPE, match_spans
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT, text_limit
from lindoma.core.settings_store import SettingsData, read_settings, update_settings
from lindoma.user_paths import UserDataPaths

# Profile-mode default via the user-data paths object; portable mode overrides
# it by re-pointing this module constant (see lindoma.cli).
SETTINGS_PATH = UserDataPaths().settings_file

DEFAULT_COOLDOWN_SECONDS = 5.0
DEFAULT_MAX_MESSAGE_AGE_S = 20.0
MAX_FILTER_SECONDS = 3600.0
# Match the RC4 on-disk contract; never ignore the tail of a saved policy.
MAX_FILTER_WORDS = 1000
MAX_FILTER_WORD_LENGTH = 100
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
# starts inside a dotted sequence (including hyphen labels), which bounds work on
# long non-domain chat messages.
_URL_RE = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|(?<![\w-])(?<![\w-]\.)(?!(?:asp|ado|vb)\.net(?![\w.-]))(?:[\w-]+\.)+"
    rf"(?:(?:{_BARE_TLDS})(?![\w-]|\.[\w-])(?::\d+)?(?:[/?#]\S*)?"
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
    swear_words: list[str] = field(default_factory=list)
    swear_mode: str = SWEAR_MODE_SKIP  # "skip" | "replace"
    preset_ids: list[str] = field(default_factory=list)  # independently enabled by chat platform
    swear_replacement: str = SWEAR_REPLACEMENT
    stream_text_limit: int = DEFAULT_TEXT_LIMIT
    test_text_limit: int = DEFAULT_TEXT_LIMIT
    match_disguised_words: bool = False
    match_extended_disguises: bool = False
    match_whole_script_disguises: bool = False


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




_Span = tuple[int, int]
_MappedText = tuple[str, list[_Span]]
_WordHits = tuple[Iterator[_Span], Iterator[_Span]]


def _matching_copy(text: str, *, preserve_latin_acute: bool = False) -> _MappedText:
    """Match disguised spellings while keeping the original speech untouched.

    Canonical clusters keep original character spans. Invisible format
    characters and explicit acute stress marks are ignored by matching only;
    a replacement covers the entire matched source span, not an offset in the
    shorter normalized string. Keep composed letters (e.g. ё and й) intact.
    Extended modes retain Latin acute diacritics rather than treating them as Russian stress.
    """
    parts: list[str] = []
    spans: list[_Span] = []
    pending: list[str] = []
    left = 0

    def flush(right: int) -> None:
        if pending:
            folded = unicodedata.normalize("NFC", "".join(pending))
            parts.append(folded)
            spans.extend([(left, right)] * len(folded))

    for pos, char in enumerate(text):
        if unicodedata.category(char) == "Cf":
            continue
        if char == "\u0301" and not (
            preserve_latin_acute and pending and unicodedata.name(pending[0], "").startswith("LATIN ")
        ):
            continue
        if pending and not unicodedata.category(char).startswith("M"):
            # NFC also joins Hangul jamo across non-mark boundaries.
            separate = unicodedata.normalize("NFC", "".join(pending)) + unicodedata.normalize("NFC", char)
            if unicodedata.normalize("NFC", separate) == separate:
                flush(pos)
                pending.clear()
                left = pos
        pending.append(char)
    flush(len(text))
    return "".join(parts), spans


def _source_spans(matches: Iterable[_Span], spans: Sequence[_Span]) -> Iterator[_Span]:
    for left, right in matches:
        if 0 <= left < right <= len(spans):
            yield spans[left][0], spans[right - 1][1]


@lru_cache(maxsize=4)
def _literal_pattern(words: tuple[str, ...], preserve_latin_acute: bool = False) -> re.Pattern[str] | None:
    # Longest first: shorter hits at the same offset cannot extend the union
    # of covered spans. A lookahead retains intersections at DIFFERENT offsets.
    # This yields at most one hit per input character, even with 1000 rules.
    terms = {_matching_copy(word, preserve_latin_acute=preserve_latin_acute)[0] for word in words}
    terms.discard("")
    alternatives = "|".join(re.escape(term) for term in sorted(terms, key=lambda x: (-len(x), x)))
    return re.compile(r"(?=(" + alternatives + r"))", re.IGNORECASE) if alternatives else None


def _manual_spans(text: str, words: Iterable[str], *, preserve_latin_acute: bool = False) -> Iterator[_Span]:
    pattern = _literal_pattern(tuple(words), preserve_latin_acute)
    if pattern is not None:
        yield from (match.span(1) for match in pattern.finditer(text))


_RUSSIAN_VOWELS = frozenset("АЕЁИОУЫЭЮЯаеёиоуыэюя")


def _stress_marker_positions(text: str) -> Iterator[int]:
    """Find one valid prefix stress mark in each maximal word-or-plus run.

    Python's Unicode word characters are exactly alphanumeric characters and
    underscore. Preserve the previous boundary semantics: a run containing
    Latin, other Cyrillic letters, digits, underscore or multiple plus signs
    is invalid as a whole; never restart the scan inside that run. Combining
    marks are boundaries, not word characters. A marker must precede a Russian
    vowel immediately. Each character is inspected once.
    """
    mark: int | None = None
    valid = True
    for pos, char in enumerate(text):
        if char == "+":
            if mark is not None:
                valid = False
            else:
                mark = pos
        elif char.isalnum() or char == "_":
            russian = "А" <= char <= "Я" or "а" <= char <= "я" or char in "Ёё"
            if not russian or (mark is not None and pos == mark + 1 and char not in _RUSSIAN_VOWELS):
                valid = False
        else:
            if valid and mark is not None and pos > mark + 1:
                yield mark
            mark, valid = None, True
    if valid and mark is not None and len(text) > mark + 1:
        yield mark


def _stressless_copy(text: str, spans: Sequence[_Span]) -> _MappedText | None:
    """Matching-only alias; attach each removed prefix mark to its vowel span."""
    if "+" not in text:
        return None
    marks = set(_stress_marker_positions(text))
    if not marks:
        return None
    parts: list[str] = []
    offsets: list[_Span] = []
    prefix: int | None = None
    for pos, (char, (left, right)) in enumerate(zip(text, spans)):
        if pos in marks:
            prefix = left
            continue
        parts.append(char)
        offsets.append((min(prefix, left) if prefix is not None else left, right))
        prefix = None
    return "".join(parts), offsets


def _normalized_terms(words: tuple[str, ...], *, preserve_latin_acute: bool = False) -> tuple[str, ...]:
    terms: list[str] = []
    for word in words:
        copy, spans = _matching_copy(word, preserve_latin_acute=preserve_latin_acute)
        terms.append(copy)
        alias = _stressless_copy(copy, spans)
        if alias is not None:
            terms.append(alias[0])
    return tuple(terms)


@lru_cache(maxsize=8)
def _disguise_keys(manual: tuple[str, ...], presets: tuple[str, ...], expanded: bool = False) -> TermKeys:
    return term_keys(_normalized_terms(manual, preserve_latin_acute=expanded),
                     _normalized_terms(presets, preserve_latin_acute=expanded), expanded=expanded)


def _word_hits(text: str, settings: FilterSettings, platform: str | None) -> _WordHits:
    expanded = settings.match_extended_disguises or settings.match_whole_script_disguises
    plain, spans = _matching_copy(text, preserve_latin_acute=expanded)
    keys = (_disguise_keys(tuple(settings.swear_words), filter_presets.enabled_terms(settings.preset_ids, platform), expanded)
            if settings.match_disguised_words else None)

    def hits(copy: str, offsets: Sequence[_Span]) -> _WordHits:
        preset = _source_spans(match_spans(copy, settings.preset_ids, platform), offsets)
        manual = _source_spans(_manual_spans(copy, settings.swear_words, preserve_latin_acute=expanded), offsets)
        if keys is not None:
            masked = masked_matches(copy, keys, extended=settings.match_extended_disguises,
                                    strict=settings.match_whole_script_disguises)
            preset = chain(preset, _source_spans(((m.start, m.end) for m in masked if m.code == "blocked_preset"), offsets))
            manual = chain(manual, _source_spans(((m.start, m.end) for m in masked if m.code == "blocked_word"), offsets))
        return preset, manual

    original = hits(plain, spans)
    alias = _stressless_copy(plain, spans)
    if alias is None:
        return original
    # Do not replace the original matcher: literal rules including '+' must
    # still work. The union also rechecks custom replacement phrases.
    normalized = hits(*alias)
    return chain(original[0], normalized[0]), chain(original[1], normalized[1])


def _email_hits(text: str) -> Iterator[_Span]:
    if "@" not in text and "＠" not in text and ":" not in text:
        return iter(())
    plain, spans = _matching_copy(text)
    return _source_spans(email_spans(plain), spans)


def _link_hits(text: str) -> Iterator[_Span]:
    plain, spans = _matching_copy(text)
    # Union whole addresses with URLs before using their original source spans.
    matches = chain(email_spans(plain), (match.span() for match in _URL_RE.finditer(plain)))
    return _source_spans(matches, spans)


def _merged_spans(hits: Iterable[_Span]) -> list[_Span]:
    merged: list[_Span] = []
    for left, right in sorted(hits):
        if merged and left < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    return merged


def _replace_spans(text: str, hits: Iterable[_Span], replacement: str) -> str | None:
    merged = _merged_spans(hits)
    if len(text) + sum(len(replacement) - (r - l) for l, r in merged) > _MAX_REPLACED_MESSAGE:
        return None
    parts: list[str] = []
    start = 0
    for left, right in merged:
        parts.extend((text[start:left], replacement))
        start = right
    return "".join(parts) + text[start:]


def _valid_phrase(value: object) -> TypeGuard[str]:
    return isinstance(value,str) and 0 < len(value) <= MAX_REPLACEMENT_LENGTH and value.isprintable() and bool(value.strip())


def validate_replacement(settings: FilterSettings) -> str:
    phrase = settings.swear_replacement
    if not _valid_phrase(phrase):
        raise ValueError("Invalid replacement phrase")
    phrase = phrase.strip()
    if settings.swear_mode == SWEAR_MODE_REPLACE and (
        next(_link_hits(phrase), None) is not None
        or any(next(hits, None) is not None
               for p in ("twitch", "youtube") for hits in _word_hits(phrase, settings, p))):
        raise ValueError("Replacement phrase matches an enabled filter")
    return phrase


class FilterPolicyError(ValueError):
    """The configured policy cannot be honored; never include profile contents."""


def _validate_rule_lists(words: object, presets: object) -> None:
    if (not isinstance(words, list) or len(words) > MAX_FILTER_WORDS
            or any(not isinstance(w, str) or not w.strip() or len(w) > MAX_FILTER_WORD_LENGTH
                   or not w.isprintable() or not w.replace("\u0301", "").strip() for w in words)):
        raise FilterPolicyError("Invalid personal filter list")
    if (not isinstance(presets, list) or len(presets) > 32
            or any(not isinstance(p, str) for p in presets)
            or set(presets) != set(filter_presets.enabled_ids(presets))):
        raise FilterPolicyError("Invalid filter preset list")


def _validate_policy(raw: object) -> None:
    if not isinstance(raw, dict):
        raise FilterPolicyError("Invalid filter settings")
    _validate_rule_lists(raw.get("swear_words", []), raw.get("preset_ids", []))
    for key in ("match_disguised_words", "match_extended_disguises", "match_whole_script_disguises"):
        if type(raw.get(key, False)) is not bool:
            raise FilterPolicyError("Invalid disguised-word filter option")
    if (raw.get("match_extended_disguises") or raw.get("match_whole_script_disguises")) and not raw.get("match_disguised_words"):
        raise FilterPolicyError("Disguise extensions require the basic filter")
    for key in ("link_mode", "swear_mode"):
        mode = raw.get(key, "skip")
        if not isinstance(mode, str) or mode.strip().lower() not in ("skip", "replace"):
            raise FilterPolicyError("Invalid filter mode")


def load_filter_settings(path: Path | None = None, *, strict: bool = False) -> FilterSettings:
    """Read a local snapshot. Speech and settings editing require strict policy.

    Tolerant reads remain available for non-policy values such as display limits.
    Missing fields are defaults; explicitly malformed speech rules are not.
    """
    try:
        raw = read_settings(path or SETTINGS_PATH, strict=strict).get("filters", {})
    except (OSError, ValueError, RecursionError):
        if strict:
            raise FilterPolicyError("Cannot read filter settings") from None
        raw = {}
    return _parse_filter_settings(raw, strict=strict)


def filter_settings_from_data(data: SettingsData, *, strict: bool = True) -> FilterSettings:
    return _parse_filter_settings(data.get("filters", {}), strict=strict)


def _parse_filter_settings(raw: object, *, strict: bool) -> FilterSettings:
    if strict:
        _validate_policy(raw)
    values: SettingsData = cast(SettingsData, raw) if isinstance(raw, dict) else {}
    settings = FilterSettings()

    def number(key: str, default: float, minimum: float) -> float:
        value = values.get(key, default)
        if isinstance(value, bool):
            return default
        try:
            n = float(cast(str | SupportsFloat | SupportsIndex, value))
        except (ValueError, TypeError, OverflowError):
            return default
        return n if math.isfinite(n) and minimum <= n <= MAX_FILTER_SECONDS else default

    settings.cooldown_seconds = number("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS, 0)
    settings.max_message_age_s = number("max_message_age_s", DEFAULT_MAX_MESSAGE_AGE_S, 0)

    settings.stream_text_limit = text_limit(values.get("stream_text_limit"))
    settings.test_text_limit = text_limit(values.get("test_text_limit"))
    settings.match_disguised_words = values.get("match_disguised_words") is True
    settings.match_extended_disguises = values.get("match_extended_disguises") is True
    settings.match_whole_script_disguises = values.get("match_whole_script_disguises") is True

    lm = str(values.get("link_mode", LINK_MODE_SKIP)).strip().lower()
    if lm in (LINK_MODE_SKIP, LINK_MODE_REPLACE):
        settings.link_mode = lm

    settings.preset_ids = list(filter_presets.enabled_ids(values.get("preset_ids")))
    sw = values.get("swear_words", [])
    if isinstance(sw, list):
        settings.swear_words = [w.strip() for w in sw[:MAX_FILTER_WORDS] if isinstance(w, str)
                                and 0 < len(w.strip()) <= MAX_FILTER_WORD_LENGTH
                                and w.strip().isprintable()]

    sm = str(values.get("swear_mode", SWEAR_MODE_SKIP)).strip().lower()
    if sm in (SWEAR_MODE_SKIP, SWEAR_MODE_REPLACE):
        settings.swear_mode = sm

    phrase = values.get("swear_replacement", SWEAR_REPLACEMENT)
    # Malformed explicit values are never silently sent to speech. Empty is a
    # fail-closed marker; the user can repair the phrase in Settings.
    settings.swear_replacement = phrase.strip() if _valid_phrase(phrase) else ""
    if strict and settings.swear_mode == SWEAR_MODE_REPLACE:
        try:
            validate_replacement(settings)
        except ValueError:
            raise FilterPolicyError("Invalid filter replacement") from None
    return settings


def save_filter_settings(settings: FilterSettings, path: Path | None = None) -> None:
    """Persist filter settings under ``filters`` (merged; other keys preserved)."""
    _validate_policy(vars(settings))
    for limit in (settings.stream_text_limit, settings.test_text_limit):
        if type(limit) is not int or limit != text_limit(limit):
            raise ValueError("Invalid text limit")
    filters = {
        "stream_text_limit": settings.stream_text_limit,
        "test_text_limit": settings.test_text_limit,
        "match_disguised_words": settings.match_disguised_words,
        "match_extended_disguises": settings.match_extended_disguises,
        "match_whole_script_disguises": settings.match_whole_script_disguises,
        "cooldown_seconds": settings.cooldown_seconds,
        "max_message_age_s": settings.max_message_age_s,
        "link_mode": settings.link_mode,
        "swear_words": list(settings.swear_words),
        "swear_mode": settings.swear_mode,
        "preset_ids": list(filter_presets.enabled_ids(settings.preset_ids)),
        "swear_replacement": validate_replacement(settings),
    }
    def merge(data: SettingsData) -> None:
        existing = data.get("filters")
        if "filters" in data:
            # Settings might have changed after the panel opened.
            _parse_filter_settings(existing, strict=True)
        data["filters"] = {**(existing if isinstance(existing, dict) else {}), **filters}
    update_settings(path or SETTINGS_PATH, merge)




class FilteredSynthesis(Exception):
    """Normalized text no longer passes the active content policy."""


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
    ) -> None:
        self._policy_invalid = False
        try:
            if settings is None:
                self._settings = load_filter_settings(path, strict=True)
            else:
                _validate_policy(vars(settings))
                self._settings = settings
        except FilterPolicyError:
            # A controller is also constructed while opening the GUI. Keep
            # that possible, but do not treat an unreadable policy as empty.
            self._settings = FilterSettings()
            self._policy_invalid = True
        self._clock = clock if clock is not None else time.monotonic
        self._last_seen: dict[str, float] = {}

    @property
    def settings(self) -> FilterSettings:
        return self._settings

    def require_valid_policy(self) -> None:
        if self._policy_invalid:
            raise FilterPolicyError("Repair or restore filter settings before starting chat")

    def check(self, user: str, text: str, *, platform: str | None = None) -> FilterDecision:
        """Run ``text`` through the filters; return the decision (no state change).

        The cooldown is checked against the last *accepted* message for ``user``;
        this method does not mutate that state — call :meth:`mark_seen` when the
        message is actually enqueued.
        """
        return self._check_content(text, platform=platform, user=user)

    def check_content(self, text: str, *, platform: str | None = None) -> FilterDecision:
        """Content-only recheck after text rewriting; never consumes cooldown."""
        return self._check_content(text, platform=platform, user=None)

    def _check_content(self, text: str, *, platform: str | None, user: str | None) -> FilterDecision:
        if self._policy_invalid:
            return FilterDecision("skip", "", "filter settings unavailable", "invalid_policy")
        s = self._settings
        if s.match_disguised_words and len(text) > _MAX_REPLACED_MESSAGE:
            return FilterDecision("skip", "", "input too long", "input_too_long")
        if platform != TEST_CHAT_SCOPE and not any(ch.isalnum() for ch in text):
            return FilterDecision("skip", "", "нет букв/цифр")

        links = list(_link_hits(text))
        if links:
            if s.link_mode != LINK_MODE_REPLACE:
                return FilterDecision("skip", "", "ссылка")
            linked = _replace_spans(text, links, LINK_REPLACEMENT)
            if linked is None or next(_link_hits(linked), None) is not None:
                return FilterDecision("skip", "", "ссылка", "replacement_invalid")
            text = linked

        if user is not None:
            now = self._clock()
            last = self._last_seen.get(user)
            if last is not None and (now - last) < s.cooldown_seconds:
                return FilterDecision("skip", "", "кулдаун")

        preset_hits, manual_hits = _word_hits(text, s, platform)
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
        output = _replace_spans(text, hits, replacement)
        # Reject newly formed spellings/URLs, including across source boundaries.
        if (output is None or next(_link_hits(output), None) is not None
            or any(next(spans, None) is not None for spans in _word_hits(output, s, platform))):
            return FilterDecision("skip", "", reason, "replacement_invalid")
        return FilterDecision("keep", output, "")

    def checked_silero_text(self, text: str, voice: str, *, platform: str | None,
                            prepare: Callable[[str, str], str] | None = None) -> tuple[str, bool]:
        """Return the exact checked input and whether moderation replaced any text."""
        from lindoma.tts.silero_text import normalize_silero_text, prepare_silero_speech, SileroInputError
        from lindoma.tts.silero_engine import SileroTextError
        try:
            raw = text
            if next(_email_hits(text), None) is not None:
                approved = self.check_content(text, platform=platform)
                if approved.action == "skip":
                    raise FilteredSynthesis(approved.reason_code)
                text = approved.text
            normalized = normalize_silero_text(text)
            decision = self.check_content(normalized, platform=platform)
            if decision.action == "skip":
                raise FilteredSynthesis(decision.reason_code)
            # Numeric spellings can themselves match blocked words. A replacement
            # is also expanded and checked, with no second cooldown or recursion.
            frontend = prepare or prepare_silero_speech
            spoken = frontend(decision.text, voice)
            expanded = self.check_content(spoken, platform=platform)
            if expanded.action == "skip":
                raise FilteredSynthesis(expanded.reason_code)
            replaced = raw != text or decision.text != normalized or expanded.text != spoken
            normalized = frontend(expanded.text, voice)
            final = self.check_content(normalized, platform=platform)
            if final.action == "skip" or final.text != normalized:
                raise FilteredSynthesis(final.reason_code if final.action == "skip" else "replacement_invalid")
            return normalized, replaced
        except SileroInputError as exc:
            if exc.code == "expanded_length":
                from lindoma.tts.silero_engine import SileroExpandedLengthError
                raise SileroExpandedLengthError() from None
            raise SileroTextError("No readable Silero input", stage_code="normalization") from None

    def allows_silero_retry(self, text: str, voice: str, *, platform: str | None) -> bool:
        from lindoma.tts.silero_text import silero_fallback_text
        # CIS may apply another accent transform after leaving this controller;
        # only authorize an alternative when we know the exact final spelling.
        if not voice.startswith("silero_ru_") or next(_email_hits(text), None) is not None:
            return False
        candidate = silero_fallback_text(text)
        if candidate is None:
            return False
        result = self.check_content(candidate, platform=platform)
        return result.action == "keep" and result.text == candidate

    def mark_seen(self, user: str) -> None:
        """Record that ``user``'s message was accepted now (starts the cooldown)."""
        self._last_seen[user] = self._clock()

def load_synthesis_timeout_s(path: Path | None = None) -> float:
    """D4: top-level ``synthesis_timeout_s`` from settings.json (default 10 s)."""
    default = 10.0  # keep in sync with runtime.DEFAULT_SYNTHESIS_TIMEOUT_S
    raw = read_settings(path or SETTINGS_PATH).get("synthesis_timeout_s")
    try:
        val = float(cast(str | SupportsFloat | SupportsIndex, raw))
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default


def protected_link_spans(text: str) -> tuple[_Span, ...]:
    """Source ranges subject to the existing address and link policy."""
    return tuple(_merged_spans(_link_hits(text)))
