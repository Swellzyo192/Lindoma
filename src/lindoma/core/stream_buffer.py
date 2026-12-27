"""One synthesis lane and one playback lane. Only the consumer dequeues."""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Generator, Hashable
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from time import perf_counter
from typing import TYPE_CHECKING, TypeAlias, TypedDict, cast

if TYPE_CHECKING:
    from lindoma.core.runtime import SimpleModeController
    from lindoma.core.author_speech import AuthorKey

SynthesisResult: TypeAlias = tuple[bytes, bool]
_RenderResult: TypeAlias = tuple[SynthesisResult | Exception, int, int]
_BufferKey: TypeAlias = tuple[str, str, int, int, str | None]


class _StreamOptionValues(TypedDict, total=False):
    depth: int
    gap_ms: int
    prewarm: bool
    retain: bool
    recover: bool
    size: int
    group_duplicates: bool
    group_window_s: int

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current


@dataclass(frozen=True)
class StreamOptions:
    depth: int = 1
    gap_ms: int = 0
    prewarm: bool = True
    retain: bool = True
    recover: bool = True

    size: int = 100
    group_duplicates: bool = False
    group_window_s: int = 3

    @classmethod
    def load(cls) -> StreamOptions:
        data = read_settings(current().settings_file)
        raw = data.get("stream_audio", {})
        legacy = data.get("queue", {})
        raw = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
        legacy = cast(dict[str, object], legacy) if isinstance(legacy, dict) else {}
        values: dict[str, int | bool] = {}
        defaults: dict[str, int | bool] = asdict(cls())
        # A private profile wins. Only absent settings inherit the RC4 keys.
        for key, default in defaults.items():
            val = raw.get(key)
            if key not in raw:
                if key == "size":
                    val = legacy.get("size")
                elif key == "depth" and type(legacy.get("prepare_ahead")) is bool:
                    val = int(cast(bool, legacy["prepare_ahead"]))
                elif key == "gap_ms":
                    seconds = legacy.get("pause_s")
                    if (type(seconds) is float or type(seconds) is int) and 0 <= seconds <= 10:
                        val = round(seconds * 1000)
            if type(val) is not type(default):
                continue
            if key == "size":
                if isinstance(val, int) and 1 <= val <= 500:
                    values[key] = val
            elif key == "group_window_s":
                if isinstance(val, int) and 2 <= val <= 5:
                    values[key] = val
            elif isinstance(val, bool):
                values[key] = val
            elif isinstance(val, int):
                values[key] = max(0, min(val, 3 if key == "depth" else 10000))
        # Keys are dataclass fields; every value has been checked against its
        # own exact default type above. Only validated overrides reach cls.
        return cls(**cast(_StreamOptionValues, values))

    def save(self) -> None:
        def merge(data: dict[str, object]) -> None:
            previous = data.get("stream_audio")
            data["stream_audio"] = {
                **(cast(dict[str, object], previous) if isinstance(previous, dict) else {}),
                **asdict(self),
            }
        update_settings(current().settings_file, merge)


class AgeClock:
    """A session clock that excludes overlapping deliberate holds exactly once.

    Arrival and actual playback timings continue to use perf_counter; only
    the freshness policy uses this clock. Held reasons form a union, not a sum.
    """
    def __init__(self, clock: Callable[[], float] = perf_counter) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._reasons: set[Hashable] = set()
        self._frozen_at: float | None = None
        self._frozen_total = 0.0

    def now(self) -> float:
        with self._lock:
            t = self._frozen_at if self._frozen_at is not None else self._clock()
            return t - self._frozen_total

    def freeze(self, reason: Hashable) -> None:
        with self._lock:
            if not self._reasons:
                self._frozen_at = self._clock()
            self._reasons.add(reason)

    def thaw(self, reason: Hashable) -> None:
        with self._lock:
            if reason not in self._reasons:
                return
            self._reasons.remove(reason)
            if not self._reasons:
                assert self._frozen_at is not None  # The first hold set it.
                self._frozen_total += self._clock() - self._frozen_at
                self._frozen_at = None

    @contextmanager
    def hold(self) -> Generator[None, None, None]:
        token = object()
        self.freeze(token)
        try:
            yield
        finally:
            self.thaw(token)


class SpeechBuffer:
    def __init__(self, owner: SimpleModeController) -> None:
        self.owner = owner
        self.ready: dict[_BufferKey, _RenderResult] = {}
        self.active: asyncio.Task[_RenderResult] | None = None
        self.key: _BufferKey | None = None

    def prune(self) -> None:
        c = self.owner
        self.ready = {k: v for k, v in self.ready.items()
                      if c._has_pending(k[0]) and k[1:4] == self.signature()}
        # Do not let a single large speculative result overflow the byte budget.
        # An uncached result is synthesized on demand; the FIFO is never dropped.
        budget = 32 * 1024**2
        for key, value in list(self.ready.items()):
            result = value[0]
            if isinstance(result, Exception):
                continue
            size = len(result[0])
            if size > budget:
                del self.ready[key]
            else:
                budget -= size
        c.ready_count = len(self.ready)

    def signature(self) -> tuple[str, int, int]:
        c = self.owner
        return c._voice_id, c._speed_revision, c._model_revision

    async def render(self, mid: str, text: str, voice: str, received: float,
                     author_input: str | None = None) -> _RenderResult:
        c = self.owner
        start = perf_counter()
        c._log.synthesis_started(engine=c._engine_name, voice_id=voice, message_id=mid)
        c.rendering = True
        result: SynthesisResult | Exception
        try:
            spoken = author_input if author_input is not None else c._mention_text(text, voice, mid)[0]
            result = await asyncio.to_thread(c._render_stream, spoken, voice)
        except Exception as exc:
            result = exc
        finally:
            c.rendering = False
        return result, round((perf_counter()-start)*1000), max(0, round((start-received)*1000))

    async def collect(self) -> None:
        if self.active is not None:
            value = await asyncio.shield(self.active)
            assert self.key is not None  # A running render always has a key.
            self.ready[self.key] = value
            self.active = None
            self.prune()

    async def collect_done(self) -> None:
        if self.active is not None and self.active.done():
            await self.collect()

    async def take(self, mid: str, text: str, voice: str, received: float,
                   author_input: str | None = None) -> _RenderResult:
        # If B is ready while speculative C is still synthesizing, play B
        # now. Waiting for C here wastes the buffer and can expire B's TTL.
        await self.collect_done()
        self.prune()
        key = (mid, *self.signature(), author_input)
        if key not in self.ready and self.active is not None:
            await self.collect()
        cached = self.ready.pop(key, None)
        self.ready = {k: v for k, v in self.ready.items() if k[0] != mid}
        self.owner.ready_count = len(self.ready)
        if cached is not None:
            return cached
        # The worker may be cancelled during native synthesis. Keep the task
        # owned and shielded until the session's finally block can join it.
        self.key = key
        self.active = asyncio.create_task(self.render(mid, text, voice, received, author_input))
        result = await asyncio.shield(self.active)
        self.active = None
        return result

    async def during(self, playback: asyncio.Task[None], current_id: str, remaining: int,
                     expected_author: AuthorKey | None = None) -> None:
        c = self.owner
        depth = min(c.options.depth, remaining)
        if c._author_mode == "change":
            # Beyond the immediate successor, the actual previous speaker is
            # unknown. A speculative first successor is reusable only if the
            # completed playback gives it the same exact author input.
            depth = min(depth, 1)
        if not depth or c._engine_name not in ("silero", "piper", "kokoro"):
            return
        if c._engine_name == "silero" and not getattr(c._engines["silero"], "has_warm_worker", True):
            # A cold/restarted worker belongs to the foreground preparation
            # path which freezes TTL, not the speculative lane.
            return
        while not playback.done() and not c._thread_stop.is_set():
            if self.active is not None:
                await asyncio.wait((self.active, playback), return_when=asyncio.FIRST_COMPLETED)
                if not self.active.done():
                    return
                await self.collect()
            self.prune()
            if playback.done() or c._pending_change is not None or c.paused:
                return
            # The normal queue still owns skip, eviction, freshness and order.
            waiting = [m for m in c.pending_messages if m.message_id != current_id]
            if len(self.ready) >= depth or any(isinstance(v[0], Exception) for v in self.ready.values()):
                return
            if sum(len(result[0]) for result, _, _ in self.ready.values()
                   if not isinstance(result, Exception)) >= 32 * 1024**2:
                return
            for m in waiting[:depth]:
                author_input = c._author_input(m.message_id, m.message, c._voice_id, expected_author)
                key = (m.message_id, *self.signature(), author_input)
                received = c._received.get(m.message_id)
                if key in self.ready or received is None:
                    continue
                if c._expired(m.message_id):
                    continue
                self.key = key
                self.active = asyncio.create_task(self.render(m.message_id, m.message, c._voice_id, received, author_input))
                break
            else:
                await asyncio.wait((playback,), timeout=.025)
