"""Opt-in address matching for incoming live chat, before speech is shortened."""

from __future__ import annotations

import unicodedata
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, cast

from lindoma.core.mention_speech import mention_spans
from lindoma.core.message_filters import protected_link_spans
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

if TYPE_CHECKING:
    from typing import Any

MAX_TARGETS = 8
MAX_PREFIX = 32


class InvalidFocusError(ValueError):
    """The saved alias, prefix or switch is not a valid focus policy."""


@dataclass(frozen=True)
class FocusSettings:
    enabled: bool = False
    twitch_aliases: tuple[str, ...] = ()
    youtube_aliases: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()

    def aliases(self, platform: str) -> tuple[str, ...]:
        if platform == "twitch":
            return self.twitch_aliases
        return self.youtube_aliases if platform == "youtube" else ()

    def configured(self, platform: str) -> bool:
        return bool(self.prefixes or self.aliases(platform))


def _normalize_alias(value: str, platform: str) -> str:
    value = value.removeprefix("@")
    probe = "@" + value
    if mention_spans(probe, platform) != ((0, len(probe)),):
        raise InvalidFocusError
    return value


def _normalize_prefix(value: str) -> str:
    value = " ".join(part for part in value.split(" ") if part)
    if not 0 < len(value) <= MAX_PREFIX or not any(c.isalnum() for c in value):
        raise InvalidFocusError
    if not all(
        c.isalnum() or c in " _-." or unicodedata.category(c).startswith("M") for c in value
    ):
        raise InvalidFocusError
    return value


def _targets(raw: object, platform: str = "") -> tuple[str, ...]:
    if not isinstance(raw, (tuple, list)):
        raise InvalidFocusError
    items = cast("list[object] | tuple[object, ...]", raw)
    if len(items) > MAX_TARGETS:
        raise InvalidFocusError
    unique: dict[str, str] = {}
    for value in items:
        if not isinstance(value, str) or len(value) > MAX_PREFIX + 1:
            raise InvalidFocusError
        word = unicodedata.normalize("NFC", value.strip())
        word = _normalize_alias(word, platform) if platform else _normalize_prefix(word)
        unique.setdefault(word.casefold(), word)
    return tuple(unique.values())


def _from_fields(data: dict[str, object]) -> FocusSettings:
    enabled = data.get("enabled", False)
    if not isinstance(enabled, bool):
        raise InvalidFocusError
    twitch = _targets(data.get("twitch_aliases", ()), "twitch")
    youtube = _targets(data.get("youtube_aliases", ()), "youtube")
    prefixes = _targets(data.get("prefixes", ()))
    return FocusSettings(enabled and bool(twitch or youtube or prefixes), twitch, youtube, prefixes)


def load() -> FocusSettings:
    raw = read_settings(current().settings_file).get("focus")
    if isinstance(raw, dict):
        try:
            return _from_fields(cast("dict[str, object]", raw))
        except ValueError:
            pass
    return FocusSettings()


def save(settings: FocusSettings) -> FocusSettings:
    checked = _from_fields(asdict(settings))

    def apply(data: dict[str, Any]) -> None:
        data["focus"] = asdict(checked)

    update_settings(current().settings_file, apply)
    return checked


def _prefix_end(text: str, prefix: str) -> int:
    folded = prefix.casefold()
    size = 0
    end = 0
    for char in text:
        end += 1
        size += len(char.casefold())
        if size >= len(folded):
            break
    else:
        return 0
    if text[:end].casefold() != folded:
        return 0
    tail = text[end:]
    if not tail or tail[0].isspace() or tail[0] in ",;:!?()[]{}…":
        return end
    if tail[0] == "." and (len(tail) == 1 or not (tail[1].isalnum() or tail[1] in "_-.")):
        return end
    return 0


def _address_token(text: str, start: int, end: int) -> bool:
    left = text.rfind(" ", 0, start) + 1
    right = text.find(" ", end)
    address = unicodedata.normalize(
        "NFKC", text[left : right if right >= 0 else len(text)]
    ).casefold()
    if "://" in address or address.startswith("mailto:"):
        return False
    if text.startswith("@", left):
        return True
    if start:
        before = unicodedata.normalize("NFKC", text[left:start])
        return not ("." in before and any(c in before for c in "/?#="))
    head = address.strip(".,;:!?()[]{}").split("/", 1)[0].split("?", 1)[0]
    host, sep, suffix = head.rpartition(".")
    return not (host and sep and len(suffix) > 1 and suffix.isalpha())


def matches(raw: str, settings: FocusSettings, platform: str) -> bool:
    if not settings.enabled or not settings.configured(platform):
        return True
    text = unicodedata.normalize("NFC", " ".join(raw.split()))
    aliases = {name.casefold() for name in settings.aliases(platform)}
    if aliases and "@" in text:
        for start, end in mention_spans(text, platform):
            if text[start + 1 : end].casefold() in aliases and _address_token(text, start, end):
                return True
    ends = [end for prefix in settings.prefixes if (end := _prefix_end(text, prefix))]
    if not ends:
        return False
    links = protected_link_spans(text)
    return any(
        _address_token(text, 0, end) and not any(left < end and right > 0 for left, right in links)
        for end in ends
    )
