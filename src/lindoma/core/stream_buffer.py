"""One synthesis lane and one playback lane. Only the consumer dequeues."""

import asyncio
from dataclasses import asdict, dataclass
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

    @classmethod
    def load(cls):
        raw = read_settings(current().settings_file).get("stream_audio", {})
        values = {}
        if isinstance(raw, dict):
            for key, default in asdict(cls()).items():
                val = raw.get(key)
                if type(val) is type(default):
                    values[key] = (
                        val
                        if isinstance(val, bool)
                        else max(0, min(val, 3 if key == "depth" else 3000))
                    )
        return cls(**values)

    def save(self):
        update_settings(
            current().settings_file, lambda data: data.update(stream_audio=asdict(self))
        )


class SpeechBuffer:
    def __init__(self, owner):
        self.owner = owner
        self.ready = {}
        self.active = None
        self.key = None

    def prune(self):
        c = self.owner
        self.ready = {
            k: v
            for k, v in self.ready.items()
            if c._has_pending(k[0]) and k[1:] == self.signature()
        }
        c.ready_count = len(self.ready)

    def signature(self):
        c = self.owner
        return c._voice_id, c._speed_revision, c._model_revision

    async def render(self, mid, text, voice, received):
        c = self.owner
        c._synth_started.add(mid)
        start = perf_counter()
        c._log.synthesis_started(engine=c._engine_name, voice_id=voice, message_id=mid)
        c.rendering = True
        try:
            result = await asyncio.to_thread(c._render_stream, text, voice)
        except Exception as exc:
            result = exc
        finally:
            c.rendering = False
        return (
            result,
            round((perf_counter() - start) * 1000),
            max(0, round((start - received) * 1000)),
        )

    async def collect(self):
        if self.active is not None:
            value = await self.active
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
        return cached if cached is not None else await self.render(mid, text, voice, received)

    async def during(self, playback, current_id, remaining):
        c = self.owner
        depth = min(c.options.depth, remaining)
        if not depth or c._engine_name not in ("silero", "piper", "kokoro", "edge"):
            return
        while not playback.done() and not c._thread_stop.is_set():
            if self.active is not None:
                await asyncio.wait((self.active, playback), return_when=asyncio.FIRST_COMPLETED)
                if not self.active.done():
                    return
                await self.collect()
            self.prune()
            if playback.done() or c._pending_change is not None or c.paused or c._skip_count:
                return
            # The normal queue still owns skip, eviction, freshness and order.
            waiting = [m for m in c.pending_messages if m.message_id != current_id]
            if len(self.ready) >= depth or any(
                isinstance(v[0], Exception) for v in self.ready.values()
            ):
                return
            if sum(len(v[0][0]) for v in self.ready.values()) >= 32 * 1024**2:
                return
            for m in waiting[:depth]:
                key = (m.message_id, *self.signature())
                received = c._received.get(m.message_id)
                if key in self.ready or received is None:
                    continue
                max_age = c._filter.settings.max_message_age_s
                if max_age > 0 and perf_counter() - received > max_age:
                    continue
                self.key = key
                c._synth_started.add(m.message_id)
                self.active = asyncio.create_task(
                    self.render(m.message_id, m.message, c._voice_id, received)
                )
                break
            else:
                await asyncio.wait((playback,), timeout=0.025)
