"""Messages that wait for speech, the pause, and the speech prepared ahead."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.core.focus_mode import FocusSettings
    from lindoma.core.speech import Speech

HISTORY_SIZE = 100
MAX_GROUP_VIEWERS = 128
MAX_VIEWER_LENGTH = 128


@dataclass(frozen=True)
class _WaitingGroup:
    started: float
    newest_at: float
    viewers: frozenset[str]


@dataclass
class PendingMessage:
    """A message as the queue panel shows it."""

    user: str
    message: str
    platform: str = "twitch"
    is_subscriber: bool = False
    is_vip: bool = False
    is_mod: bool = False
    message_id: str = ""
    group_count: int = 1
    waiting_group: _WaitingGroup | None = field(default=None, repr=False, compare=False)
    focus_policy: FocusSettings | None = field(default=None, repr=False, compare=False)


class QueueItem(NamedTuple):
    """A message as the worker takes it."""

    user: str
    text: str
    message_id: str
    received_at: float


def drain(queue: asyncio.Queue[QueueItem | None]) -> None:
    """Empty the queue but keep the ``None`` that stops the worker."""
    while not queue.empty():
        if queue.get_nowait() is None:
            queue.put_nowait(None)
            return


class PendingMessages:
    """Messages not spoken yet, in the order of arrival. Safe for any thread.

    A message that is no longer here is not spoken, even if the worker already holds it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._messages: dict[str, PendingMessage] = {}
        self._inflight: PendingMessage | None = None
        self._inflight_cancel = threading.Event()
        self._playing_id: str | None = None
        self._voice_ready_at: float | None = None

    def __contains__(self, message_id: str) -> bool:
        with self._lock:
            return message_id in self._messages

    def snapshot(self) -> list[PendingMessage]:
        with self._lock:
            return list(self._messages.values())

    @property
    def inflight(self) -> PendingMessage | None:
        """The message being synthesized or played."""
        with self._lock:
            return self._inflight

    @property
    def playing_id(self) -> str | None:
        with self._lock:
            return self._playing_id

    @playing_id.setter
    def playing_id(self, message_id: str | None) -> None:
        with self._lock:
            self._playing_id = message_id

    def add(
        self, message: PendingMessage, *, group_at: float | None = None, received_at: float = 0.0
    ) -> None:
        with self._lock:
            if group_at is not None:
                group = _WaitingGroup(group_at, received_at, frozenset({message.user.casefold()}))
                message = replace(message, waiting_group=group)
            self._messages[message.message_id] = message

    def voice_ready(self, now: float) -> None:
        with self._lock:
            self._voice_ready_at = now

    def join_group(
        self, message: PendingMessage, wall: float, received_at: float, window: int, max_age: float
    ) -> bool:
        with self._lock:
            leader = next(
                (
                    m
                    for m in reversed(self._messages.values())
                    if m.waiting_group is not None
                    and m.focus_policy is message.focus_policy
                    and m.message == message.message
                ),
                None,
            )
            if leader is None or leader is self._inflight or leader.waiting_group is None:
                return False
            group = leader.waiting_group
            viewer = message.user.casefold()
            if not 0 <= wall - group.started <= window or viewer in group.viewers:
                return False
            if len(group.viewers) >= MAX_GROUP_VIEWERS:
                return False
            if self._voice_ready_at is not None and max_age > 0:
                age = received_at - max(group.newest_at, self._voice_ready_at)
                if age > max_age:
                    return False
            self._messages[leader.message_id] = replace(
                leader,
                group_count=leader.group_count + 1,
                waiting_group=replace(
                    group, newest_at=received_at, viewers=group.viewers | {viewer}
                ),
            )
            return True

    def take_received_at(self, item: QueueItem) -> float:
        """Close the group on dequeue and return its newest arrival time."""
        with self._lock:
            message = self._messages.get(item.message_id)
            if message is not None and message.waiting_group is not None:
                self._messages[item.message_id] = replace(
                    message, waiting_group=None, focus_policy=None
                )
                return message.waiting_group.newest_at
            return item.received_at

    def claim(self, message_id: str) -> threading.Event | None:
        """Mark the message as being spoken and return the event that cancels it.

        None if the message was removed meanwhile.
        """
        with self._lock:
            self._inflight = self._messages.get(message_id)
            if self._inflight is None:
                return None
            self._inflight_cancel = threading.Event()
            return self._inflight_cancel

    def cancel(self, message_id: str) -> bool:
        """Cancel the message if it is being spoken; False for any other or a repeated call."""
        with self._lock:
            if self._inflight is None or self._inflight.message_id != message_id:
                return False
            if self._inflight_cancel.is_set():
                return False
            self._inflight_cancel.set()
            return True

    def wanted(self, message_id: str) -> bool:
        """Tell whether the speech is still needed; clearing the queue keeps the current one."""
        with self._lock:
            if self._inflight and self._inflight.message_id == message_id:
                return not self._inflight_cancel.is_set()
            return message_id in self._messages

    def cancel_inflight(self) -> None:
        with self._lock:
            self._inflight_cancel.set()

    def discard(self, message_id: str) -> None:
        with self._lock:
            self._messages.pop(message_id, None)
            if self._inflight and self._inflight.message_id == message_id:
                self._inflight = None

    def remove_waiting(self, message_id: str) -> bool:
        """Remove the message unless it is already being spoken."""
        with self._lock:
            if self._inflight and self._inflight.message_id == message_id:
                return False
            return self._messages.pop(message_id, None) is not None

    def next_waiting(self) -> PendingMessage | None:
        """Return the message after the one that plays."""
        with self._lock:
            waiting = (m for m in self._messages.values() if m.message_id != self._playing_id)
            return next(waiting, None)

    def clear(self) -> list[str]:
        with self._lock:
            current = self._inflight.message_id if self._inflight else None
            discarded = [message_id for message_id in self._messages if message_id != current]
            self._messages.clear()
            return discarded

    def reset(self) -> None:
        """Forget everything between two sessions."""
        with self._lock:
            self._messages.clear()
            self._inflight = None
            self._playing_id = None
            self._voice_ready_at = None


class SpokenMessage(NamedTuple):
    """A message played to the end; ``spoken_at`` is Unix time."""

    message: PendingMessage
    spoken_at: float


class SpokenHistory:
    """The last spoken messages, in memory only. Safe for any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._messages: deque[SpokenMessage] = deque(maxlen=HISTORY_SIZE)

    def add(self, message: PendingMessage) -> None:
        with self._lock:
            self._messages.append(SpokenMessage(message, time.time()))

    def snapshot(self) -> list[SpokenMessage]:
        with self._lock:
            return list(self._messages)

    def clear(self) -> None:
        with self._lock:
            self._messages.clear()


class PauseClock:
    """A pause switch and a clock that stands still while it is on. Safe for any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._paused_at: float | None = None
        self._paused_total = 0.0

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    def pause(self) -> None:
        with self._lock:
            if self._paused_at is None:
                self._paused_at = time.perf_counter()

    def resume(self) -> None:
        with self._lock:
            if self._paused_at is not None:
                self._paused_total += time.perf_counter() - self._paused_at
                self._paused_at = None

    def now(self) -> float:
        with self._lock:
            now = time.perf_counter() if self._paused_at is None else self._paused_at
            return now - self._paused_total


class SpeechAhead:
    """One synthesis at a time: an engine must not be called while it is busy."""

    def __init__(self, synthesize: Callable[[str, str], Speech]) -> None:
        self._synthesize = synthesize
        self._key = ("", "")
        self._task: asyncio.Task[Speech] | None = None

    @property
    def occupied(self) -> bool:
        return self._task is not None

    def prepare(self, message_id: str, text: str) -> asyncio.Task[Speech]:
        if self._task is None:
            self._key = (message_id, text)
            self._task = asyncio.create_task(asyncio.to_thread(self._synthesize, message_id, text))
        return self._task

    async def take(self, message_id: str, text: str) -> Speech:
        if self._key != (message_id, text):
            await self.discard()
        try:
            return await self.prepare(message_id, text)
        finally:
            self._task = None
            self._key = ("", "")

    async def discard(self) -> None:
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._key = ("", "")
