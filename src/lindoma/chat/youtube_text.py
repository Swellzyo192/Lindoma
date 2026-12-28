"""Read author and text from YouTube chat actions."""

from __future__ import annotations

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
class YouTubeItem:
    id: str
    author: str
    message: str


def mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def sequence(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _run_text(run: dict[str, object]) -> str:
    emoji = mapping(run.get("emoji"))
    if not emoji:
        return string(run.get("text"))
    shortcut = next((string(name) for name in sequence(emoji.get("shortcuts"))), "")
    # The id of a standard emoji is the character itself, of a custom one an opaque key.
    return shortcut or ("" if emoji.get("isCustomEmoji") else string(emoji.get("emojiId")))


def _text(field: object) -> str:
    source = mapping(field)
    runs = "".join(_run_text(mapping(run)) for run in sequence(source.get("runs")))
    return string(source.get("simpleText")) or runs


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


def read_items(actions: Iterable[object]) -> Iterator[YouTubeItem]:
    for action in actions:
        item = mapping(mapping(mapping(action).get("addChatItemAction")).get("item"))
        for kind in _RENDERERS:
            data = mapping(item.get(kind))
            message = _message(kind, data) if data else ""
            if message.strip():
                author = _text(data.get("authorName")) or "?"
                yield YouTubeItem(string(data.get("id")), author, message)
