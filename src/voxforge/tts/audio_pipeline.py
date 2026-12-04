"""AudioPipeline — full lifecycle for speak requests through instance routing."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import TYPE_CHECKING, Callable, Optional

from voxforge.tts.audio_mixer import AudioMixer, DuckMode, MixSlot
from voxforge.tts.audio_utils import apply_volume as _apply_volume, mix_pcm_streams as _mix_pcm_streams
from voxforge.tts.types import AudioMixResult, AudioRoute, InstancePriority, VoiceSource

if TYPE_CHECKING:
    from voxforge.tts.instance import InstanceManager


class PipelineState(Enum):
    IDLE = "idle"
    ROUTING = "routing"
    SPEAKING = "speaking"
    MIXING = "mixing"
    DUCKING = "ducking"
    ERROR = "error"


@dataclass
class PipelineEvent:
    """An event emitted by the pipeline."""
    type: str  # "route_enqueued", "instance_selected", "speaking", "mixed", "error"
    data: dict = field(default_factory=dict)


@dataclass
class PipelineStatus:
    """Live status of the audio pipeline."""
    state: PipelineState = PipelineState.IDLE
    queue_size: int = 0
    active_instances: int = 0
    speaking_instances: int = 0
    total_routed: int = 0
    total_mixed: int = 0
    total_errors: int = 0


class AudioPipeline:
    """Coordinates speak requests through routing, instances, mixing.

    Flow:
      speak() → enqueue route → select instance(s) → speak concurrently → mix → return
    """

    def __init__(
        self,
        instance_manager: InstanceManager,
        duck_mode: DuckMode = DuckMode.MIX,
        max_concurrent: int = 3,
    ):
        self.im = instance_manager
        self.mixer = AudioMixer(duck_mode=duck_mode)
        self.max_concurrent = max_concurrent
        self._status = PipelineStatus()
        self._on_event: Optional[Callable[[PipelineEvent], None]] = None

    @property
    def status(self) -> PipelineStatus:
        return PipelineStatus(
            state=self._status.state,
            queue_size=self.im.queue_size,
            active_instances=self.im.active_count,
            speaking_instances=self.im.speaking_count,
            total_routed=self._status.total_routed,
            total_mixed=self._status.total_mixed,
            total_errors=self._status.total_errors,
        )

    def set_event_callback(self, callback: Callable[[PipelineEvent], None]) -> None:
        self._on_event = callback

    def _emit(self, event_type: str, data: dict = None) -> None:
        if self._on_event:
            self._on_event(PipelineEvent(type=event_type, data=data or {}))

    # =========================================================
    # Main speak entry point
    # =========================================================

    async def speak(
        self,
        text: str,
        voice_id: str,
        source: VoiceSource,
        volume: float = 1.0,
        speed: float = 1.0,
        priority: InstancePriority = InstancePriority.NORMAL,
        instance_id: Optional[str] = None,
    ) -> AudioMixResult:
        """Route a speak request through the pipeline.

        Returns AudioMixResult with mixed audio output.
        """
        # 1. Create routing request
        route = AudioRoute(
            text=text,
            voice_id=voice_id,
            source=source,
            volume=volume,
            speed=speed,
            priority=priority,
            instance_id=instance_id,
        )

        # 2. Enqueue if needed
        if not self._can_speak_directly(instance_id, priority):
            self.im.enqueue(route)
            self._status.state = PipelineState.ROUTING
            self._status.total_routed += 1
            self._emit("route_enqueued", {"queue_size": self.im.queue_size})
            route = self.im.dequeue() or route  # try immediate dequeue

        # 3. Select instance(s)
        instances, single = self._select_instances(route)
        if not instances:
            self._status.total_errors += 1
            self._status.state = PipelineState.ERROR
            return AudioMixResult(mixed_audio=b"", active_count=0, failed=["no_instance"])

        # 4. Speak concurrently
        self._status.state = PipelineState.SPEAKING
        self._emit("instance_selected", {"instances": [i.id for i in instances]})

        if single:
            # Single instance — just speak
            audio = await self._speak_single(instances[0], route)
            return AudioMixResult(
                mixed_audio=audio,
                active_count=1 if audio else 0,
                failed=[] if audio else [instances[0].id],
            )

        # 5. Multiple instances — mix
        self._status.state = PipelineState.MIXING
        return await self._speak_and_mix(instances, route)

    async def speak_many(self, requests: list[AudioRoute]) -> AudioMixResult:
        """Process multiple routes through the pipeline."""
        instances = []
        for route in requests:
            inst, _ = self._select_instances(route)
            if inst:
                instances.extend(inst)
            else:
                new = self.im.create_instance(
                    name=f"Pipeline-{uuid.uuid4().hex[:6]}",
                    voice_id=route.voice_id,
                    source=route.source,
                    volume=route.volume,
                    speed=route.speed,
                    priority=route.priority,
                )
                instances.append(new)

        self._status.state = PipelineState.MIXING
        return await self._speak_and_mix(instances, requests[0] if requests else None)

    async def process_queue(self, max_items: int = 5) -> list[AudioMixResult]:
        """Process items from the routing queue."""
        results = []
        for _ in range(max_items):
            route = self.im.dequeue()
            if not route:
                break
            result = await self.speak(
                text=route.text,
                voice_id=route.voice_id,
                source=route.source,
                volume=route.volume,
                speed=route.speed,
                priority=route.priority,
                instance_id=route.instance_id,
            )
            results.append(result)
            self._status.total_mixed += 1
        self._status.state = PipelineState.IDLE
        return results

    # =========================================================
    # Internal helpers
    # =========================================================

    def _can_speak_directly(self, instance_id: Optional[str], priority: InstancePriority) -> bool:
        if instance_id:
            inst = self.im.get_instance(instance_id)
            return inst and inst.can_speak
        return self.im.active_count > 0

    def _select_instances(self, route: AudioRoute) -> tuple[list[InstanceManager.__class__], bool]:
        """Select one or more instances for the route. Returns (instances, is_single)."""
        if route.instance_id:
            inst = self.im.get_instance(route.instance_id)
            if inst and inst.can_speak:
                return [inst], True
            return [], False

        # Try to find best instance by priority
        inst = self.im.get_available_instance_by_priority(min_priority=route.priority)
        if inst:
            return [inst], True

        return [], False

    async def _speak_single(self, instance, route: AudioRoute) -> bytes:
        """Speak with a single instance."""
        try:
            audio = await instance.speak(
                text=route.text,
                on_error=self._make_error_callback(route),
            )
            # Apply instance volume on top
            audio = _apply_volume(audio, route.volume * instance.config.volume)
            self._status.total_mixed += 1
            return audio
        except Exception:
            self._status.total_errors += 1
            return b""

    async def _speak_and_mix(
        self,
        instances: list,
        route_or_routes: AudioRoute | list[AudioRoute],
    ) -> AudioMixResult:
        """Speak with multiple instances and mix."""
        routes = [route_or_routes] if isinstance(route_or_routes, AudioRoute) else route_or_routes

        async def _speak_inst(inst, route, idx):
            try:
                vol = route.volume if hasattr(route, 'volume') else (routes[idx].volume if idx < len(routes) else 1.0)
                audio = await inst.speak(
                    text=route.text if hasattr(route, 'text') else routes[idx].text,
                    on_error=self._make_error_callback(route if hasattr(route, 'text') else routes[idx]),
                )
                return audio, vol
            except Exception:
                return None, 1.0

        # Create slots for mixer
        slot_futures = [
            _speak_inst(inst, route, i)
            for i, (inst, route) in enumerate(zip(instances, routes))
        ]
        results = await asyncio.gather(*slot_futures, return_exceptions=True)

        audio_streams = []
        failed = []
        active = 0
        for i, result in enumerate(results):
            if isinstance(result, Exception) or result[0] is None:
                failed.append(instances[i].id)
            else:
                audio, vol = result
                audio_streams.append((audio, vol))
                active += 1

        mixed = _mix_pcm_streams(audio_streams) if audio_streams else b""
        self._status.total_mixed += 1
        return AudioMixResult(mixed_audio=mixed, active_count=active, failed=failed)

    @staticmethod
    def _make_error_callback(route: AudioRoute) -> Callable:
        async def _on_error(text, exc):
            pass  # handled by caller
        return _on_error
