"""Small text-only processor for the bundled synchronous pytchat client.

The SDK's display-oriented default renderer requires thumbnails, badges,
payment formatting and channel metadata. None of those are needed to read a
chat message; a missing avatar could otherwise discard the rest of the poll.
Keep polling/continuation handling in the SDK; accept only added chat items.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TypeAlias, cast
from math import isfinite


@dataclass(frozen=True, slots=True)
class _Author:
    name: str


@dataclass(frozen=True, slots=True)
class _Item:
    id: str
    author: _Author
    message: str


@dataclass(slots=True)
class _Batch:
    items: list[_Item]
    interval: float


YouTubeBatch: TypeAlias = _Batch
YouTubeItem: TypeAlias = _Item


def _mapping(value: object) -> dict[str, object]:
    """The processor reads only string keys and validates each used value."""
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _text(field: object) -> str:
    source = _mapping(field)
    simple = source.get("simpleText")
    if isinstance(simple, str):
        return simple
    runs = source.get("runs")
    if not isinstance(runs, list):
        return ""
    parts: list[str] = []
    for run in cast(list[object], runs):
        row = _mapping(run)
        text = row.get("text")
        if isinstance(text, str):
            parts.append(text)
        elif isinstance(row.get("emoji"), dict):
            emoji = _mapping(row.get("emoji"))
            shortcuts = emoji.get("shortcuts")
            shortcut = cast(list[object], shortcuts)[0] if isinstance(shortcuts, list) and shortcuts else None
            emoji_id = emoji.get("emojiId")
            if isinstance(shortcut, str):
                parts.append(shortcut)
            elif not emoji.get("isCustomEmoji") and isinstance(emoji_id, str):
                parts.append(emoji_id)
    return "".join(parts)


_RENDERERS = ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer",
              "liveChatPaidStickerRenderer", "liveChatDonationAnnouncementRenderer",
              "liveChatMembershipItemRenderer", "liveChatLegacyPaidMessageRenderer")


class YouTubeTextProcessor:
    def process(self, components: Iterable[object]) -> _Batch:
        items: list[_Item] = []
        interval = 0.0
        for component in components:
            fields = _mapping(component)
            timeout = fields.get("timeout")
            if (type(timeout) is float or type(timeout) is int) and isfinite(timeout) and timeout >= 0:
                interval += timeout
            # The bundled extractor can supply a generator, not just a list.
            actions = fields.get("chatdata")
            if actions is None:
                continue
            # pytchat provides an iterable of raw actions, including generators.
            for action in cast(Iterable[object], actions):
                add = _mapping(action).get("addChatItemAction")
                item = _mapping(add).get("item")
                item_fields = _mapping(item)
                for kind in _RENDERERS:
                    renderer = item_fields.get(kind)
                    if isinstance(renderer, dict):
                        data = cast(dict[str, object], renderer)
                        break
                else:
                    continue
                message = _text(data.get("message"))
                if not message and kind == "liveChatMembershipItemRenderer":
                    message = _text(data.get("headerSubtext")) or "Welcome New Member!"
                elif not message and kind == "liveChatLegacyPaidMessageRenderer":
                    message = " / ".join(part for part in
                                          (_text(data.get("eventText")), _text(data.get("detailText"))) if part)
                if message.strip():
                    ident = data.get("id")
                    items.append(_Item(ident if isinstance(ident, str) else "",
                                       _Author(_text(data.get("authorName")) or "?"), message))
        return _Batch(items, interval)

    def finalize(self) -> None:
        pass
