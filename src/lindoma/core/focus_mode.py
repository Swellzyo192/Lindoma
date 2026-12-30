"""Literal addresses for optional live-chat admission, not for speech rewriting."""

from __future__ import annotations

import unicodedata
from dataclasses import asdict, dataclass
from typing import cast

from lindoma.core.message_filters import is_link_word
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

MAX_TARGETS = 8
MAX_LENGTH = 32
_TWITCH_MAX = 25
_YOUTUBE_MAX = 30
_OPEN = "([{<«“\"',;:!?"
_CLOSE = ")]}>»”\"',;:!?…"


class InvalidFocusError(ValueError):
    """An invalid focus switch or address list."""


@dataclass(frozen=True)
class FocusSettings:
    enabled: bool = False
    twitch_aliases: tuple[str, ...] = ()
    youtube_aliases: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()

    def aliases(self, platform: str) -> tuple[str, ...]:
        if platform == "twitch":
            return self.twitch_aliases
        if platform == "youtube":
            return self.youtube_aliases
        return ()

    def configured(self, platform: str) -> bool:
        return bool(self.aliases(platform) or self.prefixes)


def _name_char(char: str) -> bool:
    return char.isalnum() or char in "_.-" or unicodedata.category(char).startswith("M")


def _valid_alias(name: str, platform: str) -> bool:
    if not name or not any(char.isalpha() for char in name):
        return False
    if platform == "twitch":
        return (
            len(name) <= _TWITCH_MAX
            and name.isascii()
            and all(char.isalnum() or char == "_" for char in name)
        )
    return (
        len(name) <= _YOUTUBE_MAX
        and name[0].isalnum()
        and (name[-1].isalnum() or unicodedata.category(name[-1]).startswith("M"))
        and all(map(_name_char, name))
    )


def _valid_prefix(prefix: str) -> bool:
    return (
        bool(prefix)
        and any(char.isalnum() for char in prefix)
        and all(_name_char(char) or char == " " for char in prefix)
    )


def _targets(raw: object, platform: str = "") -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        raise InvalidFocusError
    items = cast("list[object] | tuple[object, ...]", raw)
    if len(items) > MAX_TARGETS:
        raise InvalidFocusError
    values: dict[str, str] = {}
    for item in items:
        if not isinstance(item, str) or len(item) > MAX_LENGTH + 1:
            raise InvalidFocusError
        value = unicodedata.normalize("NFC", item.strip())
        if platform:
            value = value.removeprefix("@")
            valid = _valid_alias(value, platform)
        else:
            value = " ".join(value.split())
            valid = _valid_prefix(value) and len(value) <= MAX_LENGTH
        if not valid:
            raise InvalidFocusError
        values.setdefault(value.casefold(), value)
    return tuple(values.values())


def _checked(raw: dict[str, object]) -> FocusSettings:
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise InvalidFocusError
    twitch = _targets(raw.get("twitch_aliases", ()), "twitch")
    youtube = _targets(raw.get("youtube_aliases", ()), "youtube")
    prefixes = _targets(raw.get("prefixes", ()))
    return FocusSettings(enabled and bool(twitch or youtube or prefixes), twitch, youtube, prefixes)


def load() -> FocusSettings:
    raw = read_settings(current().settings_file).get("focus")
    if isinstance(raw, dict):
        try:
            return _checked(cast("dict[str, object]", raw))
        except ValueError:
            pass
    return FocusSettings()


def save(settings: FocusSettings) -> FocusSettings:
    checked = _checked(asdict(settings))
    update_settings(current().settings_file, lambda data: data.update({"focus": asdict(checked)}))
    return checked


def _prefix_matches(text: str, prefix: str) -> bool:
    if not text.startswith(prefix):
        return False
    tail = text[len(prefix) :]
    if not tail or tail[0].isspace() or tail[0] in _CLOSE:
        return True
    return tail[0] == "." and (len(tail) == 1 or not _name_char(tail[1]))


def _mentions(text: str, platform: str) -> set[str]:
    names: set[str] = set()
    for word in text.split():
        if "@" not in word or is_link_word(word):
            continue
        start = 0
        while (at := word.find("@", start)) >= 0:
            end = at + 1
            while end < len(word) and _name_char(word[end]):
                end += 1
            start = end
            name = word[at + 1 : end].rstrip(".")
            if (
                (at == 0 or word[at - 1] in _OPEN)
                and (end == len(word) or word[end] in _CLOSE)
                and _valid_alias(name, platform)
            ):
                names.add(name.casefold())
    return names


def _addresses(text: str, settings: FocusSettings, platform: str) -> set[tuple[str, str]]:
    text = unicodedata.normalize("NFC", text)
    aliases = {alias.casefold() for alias in settings.aliases(platform)}
    found = {("mention", alias) for alias in aliases & _mentions(text, platform)}
    first = text.partition(" ")[0]
    if settings.prefixes and not is_link_word(first):
        folded = text.casefold()
        for prefix in settings.prefixes:
            if _prefix_matches(folded, prefix.casefold()):
                found.add(("prefix", prefix.casefold()))
    return found


def accepts(raw: str, approved: str, settings: FocusSettings, platform: str) -> bool:
    if not settings.enabled or not settings.configured(platform):
        return True
    # A replacement phrase must not invent an address or revive one removed by moderation.
    original = _addresses(raw, settings, platform)
    return bool(original and original & _addresses(approved, settings, platform))
