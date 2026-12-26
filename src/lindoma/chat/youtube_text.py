"""Small text-only processor for the bundled synchronous pytchat client.

The SDK's display-oriented default renderer requires thumbnails, badges,
payment formatting and channel metadata. None of those are needed to read a
chat message; a missing avatar could otherwise discard the rest of the poll.
Keep polling/continuation handling in the SDK; accept only added chat items.
"""

from __future__ import annotations

from dataclasses import dataclass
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


def _text(field) -> str:
    if not isinstance(field, dict):
        return ""
    if isinstance(field.get("simpleText"), str):
        return field["simpleText"]
    runs = field.get("runs")
    if not isinstance(runs, list):
        return ""
    parts = []
    for run in runs:
        if not isinstance(run, dict):
            continue
        if isinstance(run.get("text"), str):
            parts.append(run["text"])
        elif isinstance(run.get("emoji"), dict):
            emoji = run["emoji"]
            shortcuts = emoji.get("shortcuts")
            if isinstance(shortcuts, list) and shortcuts and isinstance(shortcuts[0], str):
                parts.append(shortcuts[0])
            elif not emoji.get("isCustomEmoji") and isinstance(emoji.get("emojiId"), str):
                parts.append(emoji["emojiId"])
    return "".join(parts)


_RENDERERS = (
    "liveChatTextMessageRenderer",
    "liveChatPaidMessageRenderer",
    "liveChatPaidStickerRenderer",
    "liveChatDonationAnnouncementRenderer",
    "liveChatMembershipItemRenderer",
    "liveChatLegacyPaidMessageRenderer",
)


class YouTubeTextProcessor:
    def process(self, components) -> _Batch:
        items = []
        interval = 0.0
        for component in components:
            if not isinstance(component, dict):
                continue
            timeout = component.get("timeout")
            if type(timeout) in (float, int) and isfinite(timeout) and timeout >= 0:
                interval += timeout
            # The bundled extractor can supply a generator, not just a list.
            actions = component.get("chatdata")
            if actions is None:
                continue
            for action in actions:
                add = action.get("addChatItemAction") if isinstance(action, dict) else None
                item = add.get("item") if isinstance(add, dict) else None
                if not isinstance(item, dict):
                    continue
                for kind in _RENDERERS:
                    data = item.get(kind)
                    if isinstance(data, dict):
                        break
                else:
                    continue
                message = _text(data.get("message"))
                if not message and kind == "liveChatMembershipItemRenderer":
                    message = _text(data.get("headerSubtext")) or "Welcome New Member!"
                elif not message and kind == "liveChatLegacyPaidMessageRenderer":
                    message = " / ".join(
                        part
                        for part in (_text(data.get("eventText")), _text(data.get("detailText")))
                        if part
                    )
                if message.strip():
                    ident = data.get("id")
                    items.append(
                        _Item(
                            ident if isinstance(ident, str) else "",
                            _Author(_text(data.get("authorName")) or "?"),
                            message,
                        )
                    )
        return _Batch(items, interval)

    def finalize(self):
        pass
