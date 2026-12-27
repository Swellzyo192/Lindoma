"""TTS Instance — a single voice-speaking instance with its own engine + voice."""

from __future__ import annotations

import asyncio
import io
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from lindoma.tts.audio_pipeline import AudioPipeline
from lindoma.tts.audio_utils import apply_audio_volume, mix_audio_streams
from lindoma.tts.audio_utils import apply_volume as _apply_volume
from lindoma.tts.audio_utils import mix_pcm_streams as _mix_pcm_streams
from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.tts.kokoro_engine import KokoroEngine, KokoroModelNotReady
from lindoma.tts.kokoro_ru import KokoroRuEngine
from lindoma.tts.piper_engine import PiperEngine
from lindoma.tts.silero_cis import SileroCisEngine
from lindoma.tts.silero_engine import SileroEngine, SileroNotReadyError
from lindoma.tts.silero_text import SileroInputError
from lindoma.tts.types import (
    _PRIORITY_ORDER,
    AudioMixResult,
    AudioRoute,
    InstancePriority,
    InstanceState,
)
from lindoma.voices.engines import ENGINES
from lindoma.voices.model import Voice, VoiceSource

# ============================================
# Instance config
# ============================================


@dataclass
class InstanceConfig:
    """Configuration for a single TTS instance."""

    name: str
    voice_id: str
    source: VoiceSource
    volume: float = 1.0
    speed: float = 1.0
    priority: InstancePriority = InstancePriority.NORMAL
    language: str | None = None
    enabled: bool = True


# ============================================
# TTS Instance
# ============================================


class TTSInstance:
    """A single voice-speaking instance that wraps a TTS engine."""

    def __init__(self, config: InstanceConfig, instance_id: str = None):
        self.id: str = instance_id or str(uuid.uuid4())[:8]
        self.config = config
        self.state = InstanceState.IDLE
        self._engine: Any = self._create_engine(config)
        self._silero_inflight = False
        self._silero_cancel = None
        self._current_text: str | None = None
        self._on_speak_complete: Callable | None = None
        self._on_error: Callable | None = None

    @property
    def voice(self) -> Voice | None:
        """Return the Voice object for this instance's voice_id."""
        if not self.config.voice_id:
            return None
        # Will be populated by InstanceManager when voices are discovered
        return None

    @property
    def is_active(self) -> bool:
        return self.state in (InstanceState.IDLE, InstanceState.SPEAKING)

    @property
    def is_speaking(self) -> bool:
        return self.state == InstanceState.SPEAKING

    @property
    def can_speak(self) -> bool:
        return (
            self.config.enabled
            and self.state in (InstanceState.IDLE,)
            and not self._silero_inflight
        )

    def _create_engine(self, config: InstanceConfig):
        """Create the appropriate TTS engine for this instance."""
        source_map = {
            VoiceSource.EDGE: EdgeTTSEngine,
            VoiceSource.PIPER: PiperEngine,
            VoiceSource.KOKORO: KokoroEngine,
            VoiceSource.KOKORO_RU: KokoroRuEngine,
            VoiceSource.SILERO: SileroEngine,
            VoiceSource.SILERO_CIS: SileroCisEngine,
        }
        engine_class = source_map.get(config.source)
        if engine_class is None:
            raise ValueError(f"Unknown source: {config.source}")
        return engine_class()

    async def speak(
        self, text: str, on_complete: Callable = None, on_error: Callable = None
    ) -> bytes:
        """Speak a text using this instance's engine + voice."""
        if not self.can_speak:
            if on_error:
                await on_error(
                    f"Instance '{self.config.name}' is not available (state={self.state.value})"
                )
            raise RuntimeError(f"Instance '{self.config.name}' is not available")

        self.state = InstanceState.SPEAKING
        self._current_text = text
        if on_complete:
            self._on_speak_complete = on_complete
        if on_error:
            self._on_error = on_error

        extra = {}
        if ENGINES[self.config.source].own_process:
            from threading import Event

            self._silero_inflight = True
            self._silero_cancel = Event()
            extra["cancel_event"] = self._silero_cancel
        try:
            audio = await asyncio.to_thread(
                self._engine.speak,
                text=text,
                voice_id=self.config.voice_id,
                speed=self.config.speed,
                **extra,
            )

            # Scale the decoded frames, not the WAV header.
            audio = apply_audio_volume(audio, self.config.volume)

            self.state = InstanceState.IDLE
            self._current_text = None
            if self._on_speak_complete:
                await self._on_speak_complete(text)
            return audio

        except (SileroNotReadyError, SileroInputError, KokoroModelNotReady):
            # The instance works: the user can install the pack or send another text.
            self.state = InstanceState.IDLE
            self._current_text = None
            raise
        except asyncio.CancelledError:
            if self._silero_inflight:
                self.stop()
            raise
        except Exception as e:
            stopped = self._silero_cancel is not None and self._silero_cancel.is_set()
            self.state = InstanceState.IDLE if stopped else InstanceState.ERROR
            if self._on_error:
                await self._on_error(text, e)
            raise
        finally:
            self._silero_inflight = False
            self._silero_cancel = None

    def pause(self):
        """Pause the instance (no-op for now, would need streaming support)."""
        if self.state == InstanceState.SPEAKING:
            self.state = InstanceState.PAUSED

    def resume(self):
        """Resume the instance."""
        if self.state == InstanceState.PAUSED:
            self.state = InstanceState.IDLE

    def stop(self):
        """Stop current speech and reset state."""
        if ENGINES[self.config.source].own_process:
            if self._silero_cancel is not None:
                self._silero_cancel.set()
            self._engine.cancel()
        self.state = InstanceState.IDLE
        self._current_text = None

    def get_status(self) -> dict:
        """Return instance status for API."""
        return {
            "id": self.id,
            "name": self.config.name,
            "voice_id": self.config.voice_id,
            "source": self.config.source.value,
            "state": self.state.value,
            "volume": self.config.volume,
            "speed": self.config.speed,
            "priority": self.config.priority.value,
            "language": self.config.language,
            "enabled": self.config.enabled,
            "current_text": self._current_text,
        }


# ============================================
# Instance Manager
# ============================================


class InstanceManager:
    """Manages multiple TTS instances with lifecycle and routing."""

    def __init__(self):
        self._instances: dict[str, TTSInstance] = {}
        self._routing_queue: list[AudioRoute] = []
        self._max_instances: int = 10
        self._max_queue_size: int = 50
        self._pipeline: AudioPipeline | None = None

    @property
    def pipeline(self) -> AudioPipeline:
        if self._pipeline is None:
            self._pipeline = AudioPipeline(self)
        return self._pipeline

    @property
    def pipeline_status(self) -> dict:
        s = self.pipeline.status
        return {
            "state": s.state.value,
            "queue_size": s.queue_size,
            "active_instances": s.active_instances,
            "speaking_instances": s.speaking_instances,
            "total_routed": s.total_routed,
            "total_mixed": s.total_mixed,
            "total_errors": s.total_errors,
        }

    @property
    def instances(self) -> dict[str, TTSInstance]:
        return self._instances

    @property
    def instance_ids(self) -> list[str]:
        return list(self._instances.keys())

    @property
    def active_count(self) -> int:
        return sum(1 for i in self._instances.values() if i.can_speak)

    @property
    def speaking_count(self) -> int:
        return sum(1 for i in self._instances.values() if i.is_speaking)

    @property
    def queue_size(self) -> int:
        return len(self._routing_queue)

    def create_instance(
        self,
        name: str,
        voice_id: str,
        source: VoiceSource,
        volume: float = 1.0,
        speed: float = 1.0,
        priority: InstancePriority = InstancePriority.NORMAL,
        language: str = None,
    ) -> TTSInstance:
        """Create a new TTS instance."""
        if len(self._instances) >= self._max_instances:
            raise RuntimeError(f"Max instances ({self._max_instances}) reached")

        config = InstanceConfig(
            name=name,
            voice_id=voice_id,
            source=source,
            volume=volume,
            speed=speed,
            priority=priority,
            language=language,
        )
        instance = TTSInstance(config)
        self._instances[instance.id] = instance
        return instance

    def remove_instance(self, instance_id: str) -> bool:
        """Remove an instance by ID."""
        if instance_id in self._instances:
            instance = self._instances.pop(instance_id)
            if ENGINES[instance.config.source].own_process:
                instance._engine.close()
            return True
        return False

    def get_instance(self, instance_id: str) -> TTSInstance | None:
        """Get an instance by ID."""
        return self._instances.get(instance_id)

    def get_or_create_instance(self, name: str, voice_id: str, source: VoiceSource) -> TTSInstance:
        """Get existing instance or create new one."""
        # Try to find matching instance
        for inst in self._instances.values():
            if (
                inst.config.name == name
                and inst.config.source == source
                and inst.config.voice_id == voice_id
            ):
                return inst

        return self.create_instance(name, voice_id, source)

    def get_available_instance(self) -> TTSInstance | None:
        """Get the first available (idle) instance."""
        for inst in self._instances.values():
            if inst.can_speak:
                return inst
        return None

    def get_available_instance_by_priority(
        self, min_priority: InstancePriority = InstancePriority.NORMAL
    ) -> TTSInstance | None:
        """Get best available instance, preferring higher priority.

        Returns the instance with the highest priority that can speak,
        or None if none available.
        """
        best = None
        best_pri = _PRIORITY_ORDER.get(min_priority, 0)
        for inst in self._instances.values():
            if not inst.can_speak:
                continue
            inst_pri = _PRIORITY_ORDER.get(inst.config.priority, 0)
            if inst_pri >= best_pri:
                if best is None or inst_pri > best_pri:
                    best = inst
                    best_pri = inst_pri
        return best

    def enqueue(self, route: AudioRoute) -> bool:
        """Add an audio route to the priority queue. Returns False if full."""
        if len(self._routing_queue) >= self._max_queue_size:
            return False
        # Insert by priority (HIGH first, then NORMAL, then LOW)
        insert_idx = len(self._routing_queue)
        for i, existing in enumerate(self._routing_queue):
            if _PRIORITY_ORDER.get(route.priority, 0) > _PRIORITY_ORDER.get(existing.priority, 0):
                insert_idx = i
                break
        self._routing_queue.insert(insert_idx, route)
        return True

    def dequeue(self) -> AudioRoute | None:
        """Remove and return the highest-priority queued route."""
        if self._routing_queue:
            return self._routing_queue.pop(0)
        return None

    def clear_queue(self) -> int:
        """Clear the routing queue. Returns number of items removed."""
        count = len(self._routing_queue)
        self._routing_queue.clear()
        return count

    async def speak(
        self,
        text: str,
        voice_id: str,
        source: VoiceSource,
        volume: float = 1.0,
        speed: float = 1.0,
        priority: InstancePriority = InstancePriority.NORMAL,
        instance_id: str | None = None,
        on_error: Callable | None = None,
        *,
        temporary: bool = False,
    ) -> bytes | None:
        """Synthesize with the requested engine/voice or report no capacity.

        Explicit IDs never fall back to another instance.
        """
        created = False
        if instance_id:
            target = self.get_instance(instance_id)
            if target is None:
                raise ValueError(f"Unknown TTS instance: {instance_id}")
            if target.config.source != source or target.config.voice_id != voice_id:
                raise ValueError("Selected instance does not match the requested engine and voice")
            if not target.can_speak:
                return None
        else:
            matching = [
                candidate
                for candidate in self._instances.values()
                if candidate.can_speak
                and candidate.config.source == source
                and candidate.config.voice_id == voice_id
                and candidate.config.speed == speed
                and _PRIORITY_ORDER[candidate.config.priority] >= _PRIORITY_ORDER[priority]
            ]
            target = max(matching, key=lambda i: _PRIORITY_ORDER[i.config.priority], default=None)
            if target is None:
                if len(self._instances) >= self._max_instances:
                    return None
                target = self.create_instance(
                    name=f"Instance {len(self._instances) + 1}",
                    voice_id=voice_id,
                    source=source,
                    speed=speed,
                    priority=priority,
                )
                created = True

        try:
            audio = await target.speak(text, on_error=on_error)
            return apply_audio_volume(audio, volume)
        finally:
            if created and temporary:
                self.remove_instance(target.id)
            elif temporary and ENGINES[source].own_process:
                # The HTTP gate caps concurrent work, not the number of named
                # instances. Leave no idle Torch workers behind on this path.
                target._engine.close()

    async def mix_routes(
        self,
        routes: list[AudioRoute],
        *,
        max_concurrent: int = 1,
    ) -> AudioMixResult:
        """Keep a result for every route; new batch instances are temporary."""
        if not routes:
            return AudioMixResult(mixed_audio=b"", active_count=0, failed=[])
        capacity = max(1, self._max_instances - len(self._instances))
        gate = asyncio.Semaphore(max(1, min(max_concurrent, capacity)))

        async def synthesize(route: AudioRoute) -> bytes | None:
            async with gate:
                return await self.speak(
                    text=route.text,
                    voice_id=route.voice_id,
                    source=route.source,
                    volume=route.volume,
                    speed=route.speed,
                    priority=route.priority,
                    instance_id=route.instance_id,
                    temporary=True,
                )

        # Within a batch, don't run two requests on the same explicit ID at
        # once, and don't let automatic selection occupy an explicitly named
        # instance ahead of its own work.
        results: list[bytes | Exception | None] = [None] * len(routes)
        explicit: dict[str, list[int]] = {}
        automatic = []
        for i, route in enumerate(routes):
            if route.instance_id:
                explicit.setdefault(route.instance_id, []).append(i)
            else:
                automatic.append(i)

        async def group(indices: list[int]) -> None:
            for i in indices:
                try:
                    results[i] = await synthesize(routes[i])
                except Exception as exc:
                    results[i] = exc

        await asyncio.gather(*(group(indices) for indices in explicit.values()))
        await asyncio.gather(*(group([i]) for i in automatic))
        audio = []
        failed = []
        for i, result in enumerate(results):
            if isinstance(result, bytes) and result:
                audio.append((result, 1.0))
            else:
                failed.append(routes[i].instance_id or f"route:{i}")
        return AudioMixResult(mix_audio_streams(audio), len(audio), failed)

    async def speak_many(
        self,
        requests: list[tuple[str, str, VoiceSource]],
        volumes: list[float] | None = None,
    ) -> AudioMixResult:
        """Synthesize and mix all requests with per-request volume."""
        volumes = volumes or []
        routes = [
            AudioRoute(text, voice_id, source, volume=volumes[i] if i < len(volumes) else 1.0)
            for i, (text, voice_id, source) in enumerate(requests)
        ]
        return await self.mix_routes(routes)

    async def process_queue(self, max_processes: int = 5) -> list[bytes]:
        """Process the routing queue, speaking items one at a time."""
        results = []
        for _ in range(min(max_processes, len(self._routing_queue))):
            route = self.dequeue()
            if not route:
                break
            audio = await self.speak(
                text=route.text,
                voice_id=route.voice_id,
                source=route.source,
                volume=route.volume,
                speed=route.speed,
                priority=route.priority,
                instance_id=route.instance_id,
            )
            if audio:
                results.append(audio)
        return results

    def get_all_statuses(self) -> list[dict]:
        """Return status for all instances."""
        return [inst.get_status() for inst in self._instances.values()]
