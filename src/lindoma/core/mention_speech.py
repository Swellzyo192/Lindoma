"""Pronounce a validated viewer address without changing its displayed text."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from lindoma.core.community_voices import custom_name
from lindoma.core.message_filters import MessageFilter, load_filter_settings, protected_link_spans
from lindoma.core.settings_store import load_settings, update_settings
from lindoma.core.text_limits import MAX_RAW_CHAT
from lindoma.core.voice_downloader import own_voice
from lindoma.user_paths import current

if TYPE_CHECKING:
    from pathlib import Path

Span = tuple[int, int]
MODES = ("for", "addressed", "name", "legacy", "custom")
MAX_PREFIX = 48
_TWITCH_MAX = 25
_OTHER_MAX = 30


@dataclass(frozen=True)
class MentionSettings:
    mode: str = "for"
    prefix: str = ""


def valid_prefix(prefix: str) -> bool:
    return (
        0 < len(prefix) <= MAX_PREFIX
        and any(char.isalpha() for char in prefix)
        and all(char.isalpha() or char == " " for char in prefix)
    )


def load(path: Path | None = None) -> MentionSettings:
    saved = load_settings(path or current().settings_file)
    mode, prefix = saved.get("mention_mode"), saved.get("mention_prefix")
    if not isinstance(mode, str) or mode not in MODES:
        return MentionSettings()
    if isinstance(prefix, str) and valid_prefix(prefix):
        return MentionSettings(mode, prefix.strip())
    return MentionSettings() if mode == "custom" else MentionSettings(mode)


def save(settings: MentionSettings, path: Path | None = None) -> None:
    target = path or current().settings_file
    if settings.mode not in MODES or (
        settings.mode == "custom" and not valid_prefix(settings.prefix)
    ):
        message = "Invalid mention prefix"
        raise ValueError(message)
    prefix = settings.prefix.strip() if valid_prefix(settings.prefix) else ""
    if settings.mode == "custom":
        filters = load_filter_settings(target)
        for platform in ("twitch", "youtube"):
            decision = MessageFilter(filters, platform=platform).check_content(prefix)
            if decision.action == "skip" or decision.text != prefix:
                message = "Mention prefix matches a filter"
                raise ValueError(message)
    update_settings(
        target, lambda data: data.update({"mention_mode": settings.mode, "mention_prefix": prefix})
    )


def is_russian_voice(voice: str) -> bool:
    metadata = own_voice(voice)
    if metadata is not None and metadata.language:
        return metadata.language == "ru"
    name = custom_name(voice) or voice
    return name.lower().startswith(
        ("ru-", "ru_", "silero_ru_", "silero_cis_ru_", "kokoro_ru_", "rf_", "rm_")
    )


def _name_char(char: str) -> bool:
    return char.isalnum() or char in "_.-"


def _valid_name(name: str, platform: str | None) -> bool:
    if not name or not any(char.isalpha() for char in name):
        return False
    if platform == "twitch":
        return (
            len(name) <= _TWITCH_MAX
            and name.isascii()
            and all(char.isalnum() or char == "_" for char in name)
        )
    return len(name) <= _OTHER_MAX and name[0].isalnum() and name[-1].isalnum()


def _at_boundary(text: str, at: int) -> bool:
    return not at or text[at - 1].isspace() or text[at - 1] in "([{<,;:!?"


def _mention_end(text: str, at: int) -> int:
    end = at + 1
    while end < len(text) and _name_char(text[end]):
        end += 1
    if end < len(text) and text[end] in "@/\\+%":
        return at + 1
    return at + 1 + len(text[at + 1 : end].rstrip("."))


def mention_spans(text: str, platform: str | None) -> tuple[Span, ...]:
    if "@" not in text or len(text) > MAX_RAW_CHAT:
        return ()
    protected = protected_link_spans(text)
    spans: list[Span] = []
    pos = 0
    while (at := text.find("@", pos)) >= 0:
        end = _mention_end(text, at)
        pos = max(at + 1, end)
        if (
            _at_boundary(text, at)
            and _valid_name(text[at + 1 : end], platform)
            and not any(left < end and at < right for left, right in protected)
        ):
            spans.append((at, end))
    return tuple(spans)


def safe_prefix(text: str, limit: int, platform: str | None) -> str:
    if len(text) <= limit:
        return text
    for start, end in mention_spans(text, platform):
        if start < limit < end:
            return text[:start].rstrip()
    return text[:limit]


def _prefix(settings: MentionSettings, *, russian: bool) -> str:
    prefixes = {
        "for": "Для" if russian else "For",
        "addressed": "Обращение к" if russian else "Addressed to",
        "legacy": "Собака" if russian else "at",
        "name": "",
        "custom": settings.prefix.strip(),
    }
    return prefixes[settings.mode]


def _leading(
    text: str, spans: tuple[Span, ...], prefix: str, *, russian: bool
) -> tuple[str, int, int]:
    names: list[str] = []
    end = 0
    for left, right in spans:
        if text[end:left].strip(" ,"):
            break
        names.append(text[left + 1 : right])
        end = right
    conjunction = " и " if russian else " and "
    group = ", ".join(names[:-1]) + conjunction + names[-1] if len(names) > 1 else names[0]
    rest = text[end:].lstrip(" ,:")
    delimiter = ": " if rest and rest[0] not in ".!?" else ""
    return prefix + " " + group + delimiter, len(text) - len(rest), len(names)


def render(text: str, settings: MentionSettings, *, russian: bool, platform: str | None) -> str:
    spans = mention_spans(text, platform)
    if not spans:
        return text
    if settings.mode not in MODES or (
        settings.mode == "custom" and not valid_prefix(settings.prefix)
    ):
        settings = MentionSettings()
    prefix = _prefix(settings, russian=russian)
    parts: list[str] = []
    previous = index = 0
    if spans[0][0] == 0 and settings.mode in ("for", "addressed", "custom"):
        leading, previous, index = _leading(text, spans, prefix, russian=russian)
        parts.append(leading)
    marker = prefix + " " if settings.mode == "legacy" else ""
    for start, end in spans[index:]:
        parts.extend((text[previous:start], marker + text[start + 1 : end]))
        previous = end
    return "".join(parts) + text[previous:]
