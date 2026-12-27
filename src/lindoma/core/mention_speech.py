"""Bounded, data-only pronunciation of viewer mentions after content moderation."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from lindoma.core.settings_store import SettingsData, read_settings, update_settings
from lindoma.core.text_limits import MAX_RAW_CHAT, MAX_TEXT_LIMIT
from lindoma.user_paths import current

if TYPE_CHECKING:
    from lindoma.core.message_filters import MessageFilter

MODES = ("for", "addressed", "name", "legacy", "custom")
MAX_PREFIX = 48
Span = tuple[int, int]


@dataclass(frozen=True)
class MentionSettings:
    mode: str = "for"
    prefix: str = ""


def valid_prefix(prefix: str) -> bool:
    return (0 < len(prefix) <= MAX_PREFIX and any(c.isalpha() for c in prefix)
            and all(c.isalpha() or c == " " for c in prefix))


def load(path: Path | None = None) -> MentionSettings:
    return from_settings(read_settings(path or current().settings_file))


def from_settings(data: SettingsData) -> MentionSettings:
    mode, prefix = data.get("mention_mode", "for"), data.get("mention_prefix", "")
    if not isinstance(mode, str) or mode not in MODES:
        return MentionSettings()
    if not isinstance(prefix, str) or not valid_prefix(prefix):
        return MentionSettings() if mode == "custom" else MentionSettings(mode)
    return MentionSettings(mode, prefix.strip())


def save(settings: MentionSettings, path: Path | None = None) -> None:
    from lindoma.core.message_filters import MessageFilter, load_filter_settings
    from lindoma.core.filter_presets import TEST_CHAT_SCOPE

    destination = path or current().settings_file
    if settings.mode not in MODES or (settings.mode == "custom" and not valid_prefix(settings.prefix)):
        raise ValueError("Invalid mention prefix")
    if settings.mode == "custom":
        checker = MessageFilter(load_filter_settings(destination, strict=True))
        for scope in ("twitch", "youtube", TEST_CHAT_SCOPE):
            decision = checker.check_content(settings.prefix.strip(), platform=scope)
            if decision.action == "skip" or decision.text != settings.prefix.strip():
                raise ValueError("Mention prefix matches filter")
    def merge(data: SettingsData) -> None:
        data["mention_mode"] = settings.mode
        data["mention_prefix"] = settings.prefix.strip() if valid_prefix(settings.prefix) else ""
    update_settings(destination, merge)


def is_russian_voice(voice: str, language: str = "") -> bool:
    if language:
        return language.lower().split("-")[0].split("_")[0] == "ru"
    return voice.lower().startswith(("ru-", "ru_", "silero_ru_", "silero_cis_ru_", "kokoro_ru_", "rf_", "rm_"))


def _name_character(ch: str) -> bool:
    return ch.isalnum() or ch in "_.-"


def _valid_name(name: str, platform: str | None) -> bool:
    if not name or not any(c.isalpha() for c in name):
        return False
    if platform == "twitch":
        return len(name) <= 25 and name.isascii() and all(c.isalnum() or c == "_" for c in name)
    return (len(name) <= 30 and name[0].isalnum() and name[-1].isalnum()
            and all(_name_character(c) for c in name))


def mention_spans(text: str, platform: str | None) -> tuple[Span, ...]:
    if "@" not in text or len(text) > MAX_RAW_CHAT:
        return ()
    spans: list[Span] = []
    pos = 0
    while (at := text.find("@", pos)) >= 0:
        pos = at + 1
        if at and not (text[at - 1].isspace() or text[at - 1] in "([{<,;:!?"):
            continue
        end = pos
        while end < len(text) and _name_character(text[end]):
            end += 1
        pos = end
        if end < len(text) and text[end] in "@/\\+%":
            continue
        while end > at + 1 and text[end - 1] == ".":
            end -= 1
        if _valid_name(text[at + 1:end], platform):
            spans.append((at, end))
    return tuple(spans)


def safe_prefix(text: str, limit: int) -> str:
    """Never turn the truncated start of a handle into a different addressee."""
    if len(text) <= limit:
        return text
    if _name_character(text[limit]):
        left = limit
        while left and _name_character(text[left - 1]):
            left -= 1
        if left and text[left - 1] == "@":
            return text[:left - 1].rstrip()
    return text[:limit]


def trusted_twitch_spans(text: str, fragments: Sequence[object]) -> tuple[Span, ...]:
    if not fragments or len(text) > MAX_RAW_CHAT or len(fragments) > MAX_RAW_CHAT:
        return ()
    spans: list[Span] = []
    offset = 0
    valid = frozenset(mention_spans(text, "twitch"))
    for fragment in fragments:
        piece = getattr(fragment, "text", None)
        if not isinstance(piece, str) or not text.startswith(piece, offset):
            return ()
        end = offset + len(piece)
        if end > len(text):
            return ()
        if getattr(fragment, "type", None) == "mention" and (offset, end) in valid:
            login = getattr(getattr(fragment, "mention", None), "name", None)
            if isinstance(login, str) and piece[1:].casefold() == login.casefold():
                spans.append((offset, end))
        offset = end
    return tuple(spans) if offset == len(text) else ()


def render(text: str, settings: MentionSettings, *, russian: bool, platform: str | None,
           trusted: tuple[Span, ...] = ()) -> str:
    fallback = mention_spans(text, platform)
    # Trusted metadata is usable only against the unchanged approved source.
    spans = sorted(set(trusted) & set(fallback)) or list(fallback)
    if not spans:
        return text
    mode = settings.mode
    if mode not in MODES or (mode == "custom" and not valid_prefix(settings.prefix)):
        mode = "for"
    prefixes = {
        "for": "Для" if russian else "For",
        "addressed": "Обращение к" if russian else "Addressed to",
        "legacy": "Собака" if russian else "at",
        "custom": settings.prefix.strip(),
    }
    prefix = prefixes.get(mode, "")
    parts: list[str] = []
    previous = 0
    i = 0
    if spans[0][0] == 0 and mode in ("for", "addressed", "custom"):
        names: list[str] = []
        end = 0
        for start, right in spans:
            if text[end:start].strip(" ,"):
                break
            names.append(text[start + 1:right])
            end = right
            i += 1
        conjunction = " и " if russian else " and "
        group = ", ".join(names[:-1]) + conjunction + names[-1] if len(names) > 1 else names[0]
        rest = text[end:].lstrip(" ,:")
        delimiter = "" if not rest or rest[0] in ".!?" else ": "
        parts.append(prefix + " " + group + delimiter)
        previous = len(text) - len(rest)
    for start, end in spans[i:]:
        parts.extend((text[previous:start], ((prefix + " ") if mode == "legacy" else "") + text[start + 1:end]))
        previous = end
    return "".join(parts) + text[previous:]


def checked_speech(text: str, settings: MentionSettings, checker: MessageFilter, *,
                   russian: bool, platform: str | None, trusted: tuple[Span, ...] = ()) -> tuple[str, bool]:
    from lindoma.core.message_filters import FilteredSynthesis

    if "@" not in text:
        return text, False
    approved = checker.check_content(text, platform=platform)
    if approved.action == "skip":
        raise FilteredSynthesis(approved.reason_code)
    spoken = render(approved.text, settings, russian=russian, platform=platform,
                    trusted=trusted if approved.text == text else ())
    if len(spoken) > MAX_TEXT_LIMIT:
        raise FilteredSynthesis("input_too_long")
    checked = checker.check_content(spoken, platform=platform)
    if checked.action == "skip":
        raise FilteredSynthesis(checked.reason_code)
    if len(checked.text) > MAX_TEXT_LIMIT:
        raise FilteredSynthesis("input_too_long")
    if checked.text != spoken and mention_spans(checked.text, platform):
        raise FilteredSynthesis("replacement_invalid")
    return checked.text, approved.text != text or checked.text != spoken
