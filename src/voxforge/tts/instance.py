"""TTS Instance — a single voice-speaking instance with its own engine + voice."""

from __future__ import annotations

import asyncio
import io
import math
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, Callable, Any

from voxforge.voices.model import Voice, VoiceSource
from voxforge.tts.edge_engine import EdgeTTSEngine
from voxforge.tts.piper_engine import PiperEngine
from voxforge.tts.kokoro_engine import KokoroEngine
from voxforge.tts.audio_utils import apply_volume as _apply_volume, mix_pcm_streams as _mix_pcm_streams
from voxforge.tts.audio_pipeline import AudioPipeline
from voxforge.tts.types import (
    InstancePriority,
    InstanceState,
    AudioRoute,
    AudioMixResult,
    _PRIORITY_ORDER,
)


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
    language: Optional[str] = None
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
        self._engine = self._create_engine(config)
        self._current_text: Optional[str] = None
        self._on_speak_complete: Optional[Callable] = None
        self._on_error: Optional[Callable] = None

    @property
    def voice(self) -> Optional[Voice]:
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
        return self.config.enabled and self.state in (InstanceState.IDLE,)

    def _create_engine(self, config: InstanceConfig):
        """Create the appropriate TTS engine for this instance."""
        source_map = {
            VoiceSource.EDGE: EdgeTTSEngine,
            VoiceSource.PIPER: PiperEngine,
            VoiceSource.KOKORO: KokoroEngine,
        }
        engine_class = source_map.get(config.source)
        if engine_class is None:
            raise ValueError(f"Unknown source: {config.source}")
        return engine_class()

    async def speak(self, text: str, on_complete: Callable = None, on_error: Callable = None) -> bytes:
        """Speak a text using this instance's engine + voice."""
        if not self.can_speak:
            if on_error:
                await on_error(f"Instance '{self.config.name}' is not available (state={self.state.value})")
            raise RuntimeError(f"Instance '{self.config.name}' is not available")

        self.state = InstanceState.SPEAKING
        self._current_text = text
        if on_complete:
            self._on_speak_complete = on_complete
        if on_error:
            self._on_error = on_error

        try:
            audio = await asyncio.to_thread(
                self._engine.speak,
                text=text,
                voice_id=self.config.voice_id,
                speed=self.config.speed,
            )

            # Apply volume scaling to PCM bytes
            audio = _apply_volume(audio, self.config.volume)

            self.state = InstanceState.IDLE
            self._current_text = None
            if self._on_speak_complete:
                await self._on_speak_complete(text)
            return audio

        except Exception as e:
            self.state = InstanceState.ERROR
            if self._on_error:
                await self._on_error(text, e)
            raise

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
        self._pipeline: Optional[AudioPipeline] = None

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
            del self._instances[instance_id]
            return True
        return False

    def get_instance(self, instance_id: str) -> Optional[TTSInstance]:
        """Get an instance by ID."""
        return self._instances.get(instance_id)

    def get_or_create_instance(self, name: str, voice_id: str, source: VoiceSource) -> TTSInstance:
        """Get existing instance or create new one."""
        # Try to find matching instance
        for inst in self._instances.values():
            if inst.config.name == name and inst.config.source == source:
                return inst

        return self.create_instance(name, voice_id, source)

    def get_available_instance(self) -> Optional[TTSInstance]:
        """Get the first available (idle) instance."""
        for inst in self._instances.values():
            if inst.can_speak:
                return inst
        return None

    def get_available_instance_by_priority(
        self, min_priority: InstancePriority = InstancePriority.NORMAL
    ) -> Optional[TTSInstance]:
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

    def dequeue(self) -> Optional[AudioRoute]:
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
        instance_id: str = None,
        on_error: Callable = None,
    ) -> bytes:
        """Speak text using the best available instance.

        Routing logic:
        1. If instance_id specified, use that instance if available.
        2. Otherwise, select instance by priority (HIGH > NORMAL > LOW).
        3. If no instance available, create a new one (up to max).
        """
        target = None

        # 1. Try specified instance
        if instance_id:
            target = self._instances.get(instance_id)
            if target and target.can_speak:
                return await target.speak(text, on_error=on_error)

        # 2. Try to find best available instance by priority
        target = self.get_available_instance_by_priority(min_priority=priority)
        if target:
            return await target.speak(text, on_error=on_error)

        # 3. No available instance — create a new one (up to max)
        if len(self._instances) < self._max_instances:
            new = self.create_instance(
                name=f"Instance {len(self._instances) + 1}",
                voice_id=voice_id,
                source=source,
                volume=volume,
                speed=speed,
                priority=priority,
            )
            return await new.speak(text, on_error=on_error)

        # 4. All instances busy and max reached — return None to signal fallback
        return None

    async def speak_many(
        self,
        requests: list[tuple[str, str, VoiceSource]],
        volumes: list[float] = None,
    ) -> AudioMixResult:
        """Speak multiple texts concurrently and mix the audio.

        Args:
            requests: list of (text, voice_id, source) tuples
            volumes: optional per-request volume overrides

        Returns:
            AudioMixResult with mixed audio, active count, and any failures.
        """
        if not requests:
            return AudioMixResult(mixed_audio=b"", active_count=0, failed=[])

        volumes = volumes or [1.0] * len(requests)

        # Create instances for each request
        instances = []
        for i, (text, voice_id, source) in enumerate(requests):
            inst = self.create_instance(
                name=f"MixInst-{i}",
                voice_id=voice_id,
                source=source,
                volume=volumes[i] if i < len(volumes) else 1.0,
            )
            instances.append(inst)

        # Speak all concurrently
        async def _speak_one(inst: TTSInstance, text: str, voice_id: str, source: VoiceSource, vol: float):
            try:
                # Override volume temporarily
                orig_vol = inst.config.volume
                inst.config.volume = vol
                audio = await inst.speak(text, on_error=None)
                inst.config.volume = orig_vol
                return audio
            except Exception:
                return None

        tasks = [
            _speak_one(inst, text, vid, src, vol)
            for inst, (text, vid, src), vol in zip(
                instances, requests, volumes
            )
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Separate successful audio from failures
        audio_streams = []
        failed = []
        active = 0
        for i, result in enumerate(results):
            if isinstance(result, Exception) or result is None:
                failed.append(instances[i].id)
            elif result:
                audio_streams.append((result, volumes[i] if i < len(volumes) else 1.0))
                active += 1

        # Mix all successful audio
        mixed = _mix_pcm_streams(audio_streams) if audio_streams else b""

        return AudioMixResult(
            mixed_audio=mixed,
            active_count=active,
            failed=failed,
        )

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
