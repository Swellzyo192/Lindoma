"""Grouping gates on admitted, identical source and waiting state."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from lindoma.chat.listeners import ChatMessage
from lindoma.core import waiting_groups
from lindoma.core.message_filters import FilterSettings

if TYPE_CHECKING:
    from lindoma.core.message_queue import QueueItem
from lindoma.core.runtime import SimpleModeController


def message(user: str, text: str, *, vip: bool = False) -> ChatMessage:
    return ChatMessage(user, text, datetime.now(UTC), "twitch", is_vip=vip)


def test_grouping_is_off_by_default_and_preserves_a_waiting_leader() -> None:
    controller = SimpleModeController()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = controller._make_handler(queue)
    handler(message("alice", "hello"))
    handler(message("bob", "hello"))
    assert [m.group_count for m in controller.pending_messages] == [1, 1]
    controller._queue_settings = replace(controller._queue_settings, group_duplicates=True)
    handler = controller._make_handler(queue)
    handler(message("carol", "hello"))
    handler(message("dean", "else"))
    handler(message("eve", "hello"))
    assert [(m.user, m.group_count) for m in controller.pending_messages] == [
        ("alice", 1),
        ("bob", 1),
        ("carol", 2),
        ("dean", 1),
    ]
    assert controller.drop_counts == {"duplicate_grouped": 1}
    leader = controller.pending_messages[2].message_id
    assert controller._messages.claim(leader) is not None
    handler(message("frank", "hello"))
    assert controller.pending_messages[-1].user == "frank"
    assert controller.skip_waiting(controller.pending_messages[-1].message_id)
    handler(message("gina", "hello"))
    assert controller.pending_messages[-1].user == "gina"


def test_replacements_prefixes_same_viewers_mentions_and_roles_are_not_grouped() -> None:
    policy = FilterSettings(
        swear_words=["marker"], swear_mode="replace", swear_replacement="beep", cooldown_seconds=0
    )
    controller = SimpleModeController(filter_settings=policy, max_text=5)
    controller._queue_settings = replace(controller._queue_settings, group_duplicates=True)
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = controller._make_handler(queue)
    values = [
        message("a", "marker"),
        message("b", "marker"),
        message("a", "hello long"),
        message("b", "hello long"),
        message("a", "@sam"),
        message("b", "@sam"),
        message("a", "hi"),
        message("a", "hi"),
        message("b", "hi", vip=True),
    ]
    for item in values:
        handler(item)
    assert len(controller.pending_messages) == len(values)


def test_group_window_is_from_first_arrival_and_ttl_is_independent() -> None:
    item = message("eve", "hello")
    stamp = waiting_groups.arrival(item, item.message, 13, 0)
    assert stamp is not None
    leader = waiting_groups.Candidate("first", 10, 5, set())
    assert leader.accepts(stamp, 3, 5, 1)
    assert not leader.accepts(stamp, 2, 5, 0)
    assert not leader.accepts(stamp, 3, 7, 1)
    leader.viewers.add(stamp.viewer)
    assert not leader.accepts(stamp, 3, 5, 1)
