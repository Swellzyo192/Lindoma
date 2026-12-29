"""Messages that wait for speech, the pause, and the speech prepared ahead."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, NamedTuple

from lindoma.core.waiting_groups import MAX_GROUPS, Arrival, Candidate, GroupIdentity

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.core.speech import Speech

HISTORY_SIZE = 100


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
    arrived_at: float | None = field(default=None, repr=False, compare=False)
    newest_at: float = field(default=0.0, repr=False, compare=False)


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
        self._groups: dict[GroupIdentity, Candidate] = {}
        self.group_revision = 0
        self._voice_ready_at: float | None = None

    def __contains__(self, message_id: str) -> bool:
        with self._lock:
            return message_id in self._messages

    def snapshot(self) -> list[PendingMessage]:
        with self._lock:
            return list(self._messages.values())

    @property
    def pending_count(self) -> int:
        with self._lock:
            detached = (
                self._inflight is not None and self._inflight.message_id not in self._messages
            )
            return len(self._messages) + int(detached)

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

    def add(self, message: PendingMessage) -> None:
        with self._lock:
            self._messages[message.message_id] = message

    def invalidate_groups(self) -> None:
        with self._lock:
            self._groups.clear()
            self.group_revision += 1

    def voice_ready(self, now: float) -> None:
        with self._lock:
            self._voice_ready_at = now

    def _age(self, message: PendingMessage, now: float) -> float:
        if self._voice_ready_at is None:
            return 0.0
        return now - max(message.newest_at, self._voice_ready_at)

    def age(self, message_id: str, now: float) -> float | None:
        with self._lock:
            message = self._messages.get(message_id)
            return self._age(message, now) if message is not None else None

    def add_group(self, new: Arrival, message_id: str) -> None:
        with self._lock:
            if new.revision != self.group_revision:
                return
            self._groups.pop(new.key, None)
            if len(self._groups) >= MAX_GROUPS:
                self._groups.pop(next(iter(self._groups)))
            self._groups[new.key] = Candidate(message_id, new.wall, {new.viewer})

    def join_group(self, new: Arrival, window: int, queue_time: float, ttl: float) -> bool:
        with self._lock:
            candidate = self._groups.get(new.key)
            if new.revision != self.group_revision or candidate is None:
                return False
            leader = self._messages.get(candidate.message_id)
            if leader is None or leader is self._inflight:
                return False
            if not candidate.accepts(new, window, self._age(leader, queue_time), ttl):
                return False
            candidate.viewers.add(new.viewer)
            self._messages[candidate.message_id] = replace(
                leader, group_count=leader.group_count + 1, newest_at=queue_time
            )
            return True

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
            self._groups.clear()
            self.group_revision += 1
            return discarded

    def reset(self) -> None:
        """Forget everything between two sessions."""
        with self._lock:
            self._messages.clear()
            self._groups.clear()
            self.group_revision += 1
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

    async def discard(self) -> None:
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
