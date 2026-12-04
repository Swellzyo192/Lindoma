"""TTS engine adapters."""

from voxforge.tts._base_types import BaseEngine, TTSEngine
from voxforge.tts.edge_engine import EdgeTTSEngine
from voxforge.tts.piper_engine import PiperEngine
from voxforge.tts.kokoro_engine import KokoroEngine
from voxforge.voices.model import VoiceSource
from voxforge.tts.types import InstancePriority, InstanceState, AudioRoute, AudioMixResult
from voxforge.tts.audio_mixer import AudioMixer, DuckMode, MixSlot
from voxforge.tts.audio_utils import apply_volume as _apply_volume, mix_pcm_streams as _mix_pcm_streams
from voxforge.tts.audio_pipeline import (
    AudioPipeline,
    PipelineState,
    PipelineEvent,
    PipelineStatus,
)
from voxforge.tts.instance import (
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
