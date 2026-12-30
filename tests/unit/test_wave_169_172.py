"""Cross-feature checks for waiting groups and focus admission."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from lindoma.chat.listeners import ChatMessage
from lindoma.core import focus_mode
from lindoma.core.message_filters import FilterSettings
from lindoma.core.message_queue import PauseClock, QueueItem
from lindoma.core.queue_settings import QueueSettings
from lindoma.core.runtime import SimpleModeController

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

FOCUS = focus_mode.FocusSettings(
    enabled=True, twitch_aliases=("streamer",), youtube_aliases=("streamer",), prefixes=("вопрос",)
)


def _controller() -> SimpleModeController:
    ctl = SimpleModeController(engines={}, filter_settings=FilterSettings(cooldown_seconds=0))
    ctl._queue_settings = QueueSettings(group_duplicates=True)
    return ctl


def _chat(user: str, text: str) -> ChatMessage:
    return ChatMessage(user, text, datetime.now(UTC), "twitch")


def test_focus_changes_do_not_group_with_leaders_from_prior_policy() -> None:
    ctl = _controller()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = ctl._make_handler(queue)
    off = replace(FOCUS, enabled=False)
    ctl.set_focus(off)
    handler(_chat("first", "@streamer hello"))
    ctl.set_focus(FOCUS)
    handler(_chat("second", "@streamer hello"))
    ctl.set_focus(off)
    handler(_chat("third", "@streamer hello"))
    handler(_chat("fourth", "@streamer hello"))
    assert [m.user for m in ctl.pending_messages] == ["first", "second", "third"]
    assert [m.group_count for m in ctl.pending_messages] == [1, 1, 2]
    assert ctl.drop_counts == {"duplicate_grouped": 1}


def test_deferred_intake_uses_its_own_policy_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    ctl = _controller()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    callbacks: list[tuple[Callable[..., None], tuple[object, ...]]] = []

    def schedule(callback: Callable[..., None], *args: object) -> bool:
        callbacks.append((callback, args))
        return True

    monkeypatch.setattr(ctl, "_call_in_loop", schedule)
    handler = ctl._make_handler(queue)
    ctl.set_focus(replace(FOCUS, enabled=False))
    handler(_chat("first", "@streamer hello"))
    handler(_chat("old", "unaddressed while off"))
    ctl.set_focus(FOCUS)
    handler(_chat("second", "@streamer hello"))
    handler(_chat("new", "unaddressed while on"))
    for callback, args in callbacks:
        callback(*args)
    assert [m.user for m in ctl.pending_messages] == ["first", "old", "second"]
    assert [m.group_count for m in ctl.pending_messages] == [1, 1, 1]
    assert ctl.drop_counts == {"focus_filtered": 1}


def test_focus_toggle_keeps_the_newest_age_and_count_of_an_old_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamp = [100.0]

    def now(_clock: PauseClock) -> float:
        return stamp[0]

    monkeypatch.setattr(PauseClock, "now", now)
    ctl = _controller()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = ctl._make_handler(queue)
    ctl.set_focus(replace(FOCUS, enabled=False))
    handler(_chat("first", "@streamer hello"))
    stamp[0] = 102.0
    handler(_chat("second", "@streamer hello"))
    ctl.set_focus(FOCUS)
    first = queue.get_nowait()
    assert first is not None
    assert ctl.pending_messages[0].group_count == 2
    assert ctl._messages.take_received_at(first) == 102.0
