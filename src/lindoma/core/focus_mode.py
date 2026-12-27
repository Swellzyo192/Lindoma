"""Optional exact-address admission policy for live chat."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import cast
from pathlib import Path

from lindoma.core.mention_speech import Span, mention_spans
from lindoma.core.message_filters import protected_link_spans
from lindoma.core.settings_store import SettingsData, read_settings, update_settings
from lindoma.core.text_limits import MAX_RAW_CHAT
from lindoma.user_paths import current

MAX_TARGETS = 8
MAX_PREFIX = 32


@dataclass(frozen=True)
class FocusSettings:
    enabled: bool = False
    twitch_aliases: tuple[str, ...] = ()
    youtube_aliases: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()

    def configured_for(self, platform: str) -> bool:
        return bool(self.prefixes or self.aliases_for(platform))

    def aliases_for(self, platform: str) -> tuple[str, ...]:
        if platform == "twitch":
            return self.twitch_aliases
        if platform == "youtube":
            return self.youtube_aliases
        return ()


def _targets(values: object, platform: str | None) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise ValueError("Invalid focus target count")
    items = cast(list[object] | tuple[object, ...], values)
    if len(items) > MAX_TARGETS:
        raise ValueError("Invalid focus target count")
    targets: list[str] = []
    keys: set[str] = set()
    for raw in items:
        if not isinstance(raw, str) or len(raw) > MAX_PREFIX + 1:
            raise ValueError("Invalid focus target")
        value = unicodedata.normalize("NFC", raw.strip())
        if platform:
            value = value.removeprefix("@")
            probe = "@" + value
            valid = mention_spans(probe, platform) == ((0, len(probe)),)
        else:
            value = " ".join(part for part in value.split(" ") if part)
            valid = (0 < len(value) <= MAX_PREFIX and any(c.isalnum() for c in value)
                     and all(c.isalnum() or c in " _-." or unicodedata.category(c).startswith("M") for c in value))
        if not valid:
            raise ValueError("Invalid focus target")
        key = value.casefold()
        if key not in keys:
            keys.add(key)
            targets.append(value)
    return tuple(targets)


def normalized(settings: FocusSettings) -> FocusSettings:
    if type(settings.enabled) is not bool:
        raise ValueError("Invalid focus state")
    twitch = _targets(settings.twitch_aliases, "twitch")
    youtube = _targets(settings.youtube_aliases, "youtube")
    prefixes = _targets(settings.prefixes, None)
    return FocusSettings(settings.enabled and bool(twitch or youtube or prefixes), twitch, youtube, prefixes)


def load(path: Path | None = None) -> FocusSettings:
    try:
        data = read_settings(path or current().settings_file)
        raw = data.get("focus")
        if not isinstance(raw, dict):
            return FocusSettings()
        stored = cast(SettingsData, raw)
        if type(stored.get("enabled", False)) is not bool:
            return FocusSettings()
        twitch = _targets(stored.get("twitch_aliases", ()), "twitch")
        youtube = _targets(stored.get("youtube_aliases", ()), "youtube")
        prefixes = _targets(stored.get("prefixes", ()), None)
        return FocusSettings(stored.get("enabled") is True and bool(twitch or youtube or prefixes),
                             twitch, youtube, prefixes)
    except (OSError, ValueError, RecursionError):
        return FocusSettings()


def save(settings: FocusSettings, path: Path | None = None) -> FocusSettings:
    policy = normalized(settings)

    def merge(data: SettingsData) -> None:
        data["focus"] = {
            "enabled": policy.enabled,
            "twitch_aliases": list(policy.twitch_aliases),
            "youtube_aliases": list(policy.youtube_aliases),
            "prefixes": list(policy.prefixes),
        }

    update_settings(path or current().settings_file, merge)
    return policy


def _prefix_boundary(text: str, end: int) -> bool:
    if end == len(text):
        return True
    char = text[end]
    if char == ".":
        return end + 1 == len(text) or not (text[end + 1].isalnum() or text[end + 1] in "_.-")
    return char.isspace() or char in ",;:!?()[]{}…"


def _prefix_span(text: str, folded: str, prefix: str) -> Span | None:
    if not folded.startswith(prefix) or not _prefix_boundary(folded, len(prefix)):
        return None
    size = 0
    for end, char in enumerate(text, start=1):
        size += len(char.casefold())
        if size == len(prefix):
            return 0, end
        if size > len(prefix):
            break
    return None


def _url_like_token(text: str, span: Span) -> bool:
    start, end = span
    # Unknown URL schemes are not necessarily covered by the existing speech
    # policy. Never turn a mention/prefix inside one into an address match.
    while start and not text[start - 1].isspace():
        start -= 1
    while end < len(text) and not text[end].isspace():
        end += 1
    token = unicodedata.normalize("NFKC", text[start:end]).casefold()
    if "://" in token or token.startswith("mailto:"):
        return True
    head = text[start:span[0]]
    if "." in head and any(c in head for c in "/?#="):
        return True
    if span[0] == 0 and not token.startswith("@"):
        host = token.strip(".,;:!?()[]{}").split("/", 1)[0].split("?", 1)[0]
        labels = host.split(".")
        if len(labels) > 1 and len(labels[-1]) >= 2 and labels[-1].isalpha():
            return all(label and all(c.isalnum() or c == "-" for c in label) for label in labels)
    return False


def matches(text: str, settings: FocusSettings, *, platform: str, trusted: tuple[Span, ...] = ()) -> bool:
    if not settings.enabled or not settings.configured_for(platform):
        return True
    if len(text) > MAX_RAW_CHAT:
        return False
    source = unicodedata.normalize("NFC", " ".join(text.split()))
    folded = source.casefold()
    aliases = frozenset(alias.casefold() for alias in settings.aliases_for(platform))
    candidates: list[Span] = []
    if aliases and "@" in source:
        fallback = mention_spans(source, platform)
        spans = sorted(set(trusted) & set(fallback)) if source == text and trusted else []
        for start, end in spans or fallback:
            if source[start + 1:end].casefold() in aliases:
                candidates.append((start, end))
    candidates.extend(span for prefix in settings.prefixes if (span := _prefix_span(source, folded, prefix.casefold())) is not None)
    if not candidates:
        return False
    links = protected_link_spans(source)
    return any(not _url_like_token(source, span)
               and not any(span[0] < right and left < span[1] for left, right in links)
               for span in candidates)
