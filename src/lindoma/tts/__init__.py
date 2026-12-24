"""TTS engine adapters."""

from lindoma.tts._base_types import BaseEngine, TTSEngine
from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.tts.piper_engine import PiperEngine
from lindoma.tts.kokoro_engine import KokoroEngine
from lindoma.tts.silero_engine import SileroEngine
from lindoma.voices.model import VoiceSource
from lindoma.tts.types import InstancePriority, InstanceState, AudioRoute, AudioMixResult
from lindoma.tts.audio_mixer import AudioMixer, DuckMode, MixSlot
from lindoma.tts.audio_utils import (
    apply_volume as _apply_volume,
    mix_pcm_streams as _mix_pcm_streams,
)
from lindoma.tts.audio_pipeline import (
    AudioPipeline,
    PipelineState,
    PipelineEvent,
    PipelineStatus,
)
from lindoma.tts.instance import (
    InstanceManager,
    TTSInstance,
    InstanceConfig,
)

__all__ = [
    "BaseEngine",
    "TTSEngine",
    "EdgeTTSEngine",
    "PiperEngine",
    "KokoroEngine",
    "SileroEngine",
    "TTSInstance",
    "InstanceManager",
    "InstanceConfig",
    "InstanceState",
    "InstancePriority",
    "AudioRoute",
    "AudioMixResult",
    "_apply_volume",
    "_mix_pcm_streams",
    "AudioMixer",
    "DuckMode",
    "MixSlot",
    "AudioPipeline",
    "PipelineState",
    "PipelineEvent",
    "PipelineStatus",
]
