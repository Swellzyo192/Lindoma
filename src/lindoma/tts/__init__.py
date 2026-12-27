"""TTS engine adapters."""

from lindoma.tts._base_types import BaseEngine, TTSEngine
from lindoma.tts.audio_mixer import AudioMixer, DuckMode, MixSlot
from lindoma.tts.audio_pipeline import (
    AudioPipeline,
    PipelineEvent,
    PipelineState,
    PipelineStatus,
)
from lindoma.tts.audio_utils import apply_volume as _apply_volume
from lindoma.tts.audio_utils import mix_pcm_streams as _mix_pcm_streams
from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.tts.instance import (
    InstanceConfig,
    InstanceManager,
    TTSInstance,
)
from lindoma.tts.kokoro_engine import KokoroEngine
from lindoma.tts.piper_engine import PiperEngine
from lindoma.tts.silero_engine import SileroEngine
from lindoma.tts.types import AudioMixResult, AudioRoute, InstancePriority, InstanceState
from lindoma.voices.model import VoiceSource

__all__ = [
    "AudioMixResult",
    "AudioMixer",
    "AudioPipeline",
    "AudioRoute",
    "BaseEngine",
    "DuckMode",
    "EdgeTTSEngine",
    "InstanceConfig",
    "InstanceManager",
    "InstancePriority",
    "InstanceState",
    "KokoroEngine",
    "MixSlot",
    "PipelineEvent",
    "PipelineState",
    "PipelineStatus",
    "PiperEngine",
    "SileroEngine",
    "TTSEngine",
    "TTSInstance",
    "_apply_volume",
    "_mix_pcm_streams",
]
