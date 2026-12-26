"""AudioPipeline — full lifecycle for speak requests through instance routing."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Callable, Optional

from lindoma.tts.audio_mixer import AudioMixer, DuckMode
from lindoma.tts.types import AudioMixResult, AudioRoute, InstancePriority, VoiceSource

if TYPE_CHECKING:
    from lindoma.tts.instance import InstanceManager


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
    data: dict[str, object] = field(default_factory=dict)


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
      speak() → select matching instance(s) → synthesize → mix → return
    """

    def __init__(
        self,
        instance_manager: InstanceManager,
        duck_mode: DuckMode = DuckMode.MIX,
        max_concurrent: int = 3,
    ) -> None:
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

    def _emit(self, event_type: str, data: dict[str, object] | None = None) -> None:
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
        route = AudioRoute(text, voice_id, source, volume, speed, priority, instance_id)
        return await self._render([route], PipelineState.SPEAKING)

    async def speak_many(self, requests: list[AudioRoute]) -> AudioMixResult:
        """Process each route exactly once, preserving its requested engine."""
        return await self._render(requests, PipelineState.MIXING)

    async def _render(self, requests: list[AudioRoute], state: PipelineState) -> AudioMixResult:
        if not requests:
            return AudioMixResult(mixed_audio=b"", active_count=0, failed=[])
        self._status.state = state
        self._status.total_routed += len(requests)
        self._emit("routes_started", {"count": len(requests)})
        try:
            result = await self.im.mix_routes(requests, max_concurrent=self.max_concurrent)
        finally:
            self._status.state = PipelineState.IDLE
        self._status.total_errors += len(result.failed)
        self._status.total_mixed += bool(result.active_count)
        return result

    async def process_queue(self, max_items: int = 5) -> list[AudioMixResult]:
        """Process items from the routing queue."""
        results: list[AudioMixResult] = []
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
        return results
