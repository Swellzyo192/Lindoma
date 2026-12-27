"""A full queue loses its oldest message, but not for a message the user removed."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from lindoma.chat.listeners import ChatMessage
from lindoma.core.runtime import SimpleModeController

if TYPE_CHECKING:
    from lindoma.core.message_queue import QueueItem


def test_removed_message_frees_its_place() -> None:
    controller = SimpleModeController()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue(maxsize=2)
    handler = controller._make_handler(queue)

    def waiting_after(text: str) -> list[str]:
        handler(ChatMessage(f"user {text}", text, datetime.now(UTC), "twitch"))
        return [message.message for message in controller.pending_messages]

    waiting_after("one")
    waiting_after("two")
    assert controller.skip_waiting(controller.pending_messages[-1].message_id)
    assert waiting_after("three") == ["one", "three"]
    assert waiting_after("four") == ["three", "four"]
    assert controller.drop_counts["queue_full"] == 1
