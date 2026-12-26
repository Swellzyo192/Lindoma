"""One synthesis lane and one playback lane. Only the consumer dequeues."""
import asyncio
import threading
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from time import perf_counter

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

    @classmethod
    def load(cls):
        data = read_settings(current().settings_file)
        raw = data.get("stream_audio", {})
        legacy = data.get("queue", {})
        raw = raw if isinstance(raw, dict) else {}
        legacy = legacy if isinstance(legacy, dict) else {}
        values = {}
        # A private profile wins. Only absent settings inherit the RC4 keys.
        for key, default in asdict(cls()).items():
            val = raw.get(key)
            if key not in raw:
                if key == "size":
                    val = legacy.get("size")
                elif key == "depth" and type(legacy.get("prepare_ahead")) is bool:
                    val = int(legacy["prepare_ahead"])
                elif key == "gap_ms":
                    seconds = legacy.get("pause_s")
                    if type(seconds) in (float, int) and 0 <= seconds <= 10:
                        val = round(seconds * 1000)
            if type(val) is not type(default):
                continue
            if key == "size":
                if 1 <= val <= 500:
                    values[key] = val
            elif isinstance(val, bool):
                values[key] = val
            else:
                values[key] = max(0, min(val, 3 if key == "depth" else 10000))
        return cls(**values)

    def save(self):
        def merge(data):
            previous = data.get("stream_audio")
            data["stream_audio"] = {
                **(previous if isinstance(previous, dict) else {}),
                **asdict(self),
            }
        update_settings(current().settings_file, merge)


class AgeClock:
    """A session clock that excludes overlapping deliberate holds exactly once.

    Arrival and actual playback timings continue to use perf_counter; only
    the freshness policy uses this clock. Held reasons form a union, not a sum.
    """
    def __init__(self, clock=perf_counter):
        self._clock = clock
        self._lock = threading.Lock()
        self._reasons = set()
        self._frozen_at = None
        self._frozen_total = 0.0

    def now(self):
        with self._lock:
            t = self._frozen_at if self._frozen_at is not None else self._clock()
            return t - self._frozen_total

    def freeze(self, reason):
        with self._lock:
            if not self._reasons:
                self._frozen_at = self._clock()
            self._reasons.add(reason)

    def thaw(self, reason):
        with self._lock:
            if reason not in self._reasons:
                return
            self._reasons.remove(reason)
            if not self._reasons:
                self._frozen_total += self._clock() - self._frozen_at
                self._frozen_at = None

    @contextmanager
    def hold(self):
        token = object()
        self.freeze(token)
        try:
            yield
        finally:
            self.thaw(token)


class SpeechBuffer:
    def __init__(self, owner):
        self.owner = owner
        self.ready = {}
        self.active = None
        self.key = None

    def prune(self):
        c = self.owner
        self.ready = {k: v for k, v in self.ready.items()
                      if c._has_pending(k[0]) and k[1:] == self.signature()}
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

    def signature(self):
        c = self.owner
        return c._voice_id, c._speed_revision, c._model_revision

    async def render(self, mid, text, voice, received):
        c = self.owner
        start = perf_counter()
        c._log.synthesis_started(engine=c._engine_name, voice_id=voice, message_id=mid)
        c.rendering = True
        try:
            result = await asyncio.to_thread(c._render_stream, text, voice)
        except Exception as exc:
            result = exc
        finally:
            c.rendering = False
        return result, round((perf_counter()-start)*1000), max(0, round((start-received)*1000))

    async def collect(self):
        if self.active is not None:
            value = await asyncio.shield(self.active)
            self.ready[self.key] = value
            self.active = None
            self.prune()

    async def collect_done(self):
        if self.active is not None and self.active.done():
            await self.collect()

    async def take(self, mid, text, voice, received):
        # If B is ready while speculative C is still synthesizing, play B
        # now. Waiting for C here wastes the buffer and can expire B's TTL.
        await self.collect_done()
        self.prune()
        key = (mid, *self.signature())
        if key not in self.ready and self.active is not None:
            await self.collect()
        cached = self.ready.pop(key, None)
        self.owner.ready_count = len(self.ready)
        if cached is not None:
            return cached
        # The worker may be cancelled during native synthesis. Keep the task
        # owned and shielded until the session's finally block can join it.
        self.key = key
        self.active = asyncio.create_task(self.render(mid, text, voice, received))
        result = await asyncio.shield(self.active)
        self.active = None
        return result

    async def during(self, playback, current_id, remaining):
        c = self.owner
        depth = min(c.options.depth, remaining)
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
            if sum(len(v[0][0]) for v in self.ready.values()) >= 32 * 1024**2:
                return
            for m in waiting[:depth]:
                key = (m.message_id, *self.signature())
                received = c._received.get(m.message_id)
                if key in self.ready or received is None:
                    continue
                if c._expired(m.message_id):
                    continue
                self.key = key
                self.active = asyncio.create_task(self.render(m.message_id, m.message, c._voice_id, received))
                break
            else:
                await asyncio.wait((playback,), timeout=.025)
