"""Read author and text from YouTube chat actions.

The default pytchat renderer also needs avatars, badges and emoji pictures: one
missing field drops the message or, for a single-size avatar, the whole poll.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

_MEMBERSHIP = "liveChatMembershipItemRenderer"
_LEGACY_PAID = "liveChatLegacyPaidMessageRenderer"
_RENDERERS = (
    "liveChatTextMessageRenderer",
    "liveChatPaidMessageRenderer",
    "liveChatDonationAnnouncementRenderer",
    _MEMBERSHIP,
    _LEGACY_PAID,
)


@dataclass(frozen=True, slots=True)
class YouTubeAuthor:
    name: str


@dataclass(frozen=True, slots=True)
class YouTubeItem:
    id: str
    author: YouTubeAuthor
    message: str


@dataclass(frozen=True, slots=True)
class YouTubeBatch:
    items: list[YouTubeItem]
    interval: float


def _mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _sequence(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _run_text(run: dict[str, object]) -> str:
    emoji = _mapping(run.get("emoji"))
    if not emoji:
        return _string(run.get("text"))
    shortcut = next((_string(name) for name in _sequence(emoji.get("shortcuts"))), "")
    # The id of a standard emoji is the character itself, of a custom one an opaque key.
    return shortcut or ("" if emoji.get("isCustomEmoji") else _string(emoji.get("emojiId")))


def _text(field: object) -> str:
    source = _mapping(field)
    runs = "".join(_run_text(_mapping(run)) for run in _sequence(source.get("runs")))
    return _string(source.get("simpleText")) or runs


def _message(kind: str, data: dict[str, object]) -> str:
    message = _text(data.get("message"))
    if message:
        return message
    if kind == _MEMBERSHIP:
        return _text(data.get("headerSubtext")) or "Welcome New Member!"
    if kind == _LEGACY_PAID:
        return " / ".join(
            filter(None, (_text(data.get("eventText")), _text(data.get("detailText"))))
        )
    return ""


def _items(actions: Iterable[object]) -> Iterator[YouTubeItem]:
    for action in actions:
        item = _mapping(_mapping(_mapping(action).get("addChatItemAction")).get("item"))
        for kind in _RENDERERS:
            data = _mapping(item.get(kind))
            message = _message(kind, data) if data else ""
            if message.strip():
                author = YouTubeAuthor(_text(data.get("authorName")) or "?")
                yield YouTubeItem(_string(data.get("id")), author, message)


class YouTubeTextProcessor:
    """Processor for ``pytchat.create``."""

    def process(self, components: Iterable[object]) -> YouTubeBatch:
        items: list[YouTubeItem] = []
        interval = 0.0
        for component in map(_mapping, components):
            timeout = component.get("timeout")
            if isinstance(timeout, (int, float)) and math.isfinite(timeout):
                interval += max(0.0, timeout)
            items.extend(_items(cast("Iterable[object]", component.get("chatdata") or ())))
        return YouTubeBatch(items, interval)

    def finalize(self) -> None:
        """Nothing to release; pytchat calls this on termination."""
