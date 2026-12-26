"""Public TTS exports. Import optional backends only when requested."""
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.tts._base_types import BaseEngine as BaseEngine, TTSEngine as TTSEngine
    from lindoma.tts.audio_mixer import AudioMixer as AudioMixer, DuckMode as DuckMode, MixSlot as MixSlot
    from lindoma.tts.audio_pipeline import (
        AudioPipeline as AudioPipeline, PipelineState as PipelineState,
        PipelineEvent as PipelineEvent, PipelineStatus as PipelineStatus,
    )
    from lindoma.tts.audio_utils import apply_volume as _apply_volume, mix_pcm_streams as _mix_pcm_streams
    from lindoma.tts.edge_engine import EdgeTTSEngine as EdgeTTSEngine
    from lindoma.tts.instance import InstanceManager as InstanceManager, TTSInstance as TTSInstance, InstanceConfig as InstanceConfig
    from lindoma.tts.kokoro_engine import KokoroEngine as KokoroEngine
    from lindoma.tts.piper_engine import PiperEngine as PiperEngine
    from lindoma.tts.silero_engine import SileroEngine as SileroEngine
    from lindoma.tts.types import (
        InstancePriority as InstancePriority, InstanceState as InstanceState,
        AudioRoute as AudioRoute, AudioMixResult as AudioMixResult,
    )
    from lindoma.voices.model import VoiceSource as VoiceSource

_EXPORTS = {
    'BaseEngine': ('lindoma.tts._base_types', 'BaseEngine'),
    'TTSEngine': ('lindoma.tts._base_types', 'TTSEngine'),
    'EdgeTTSEngine': ('lindoma.tts.edge_engine', 'EdgeTTSEngine'),
    'PiperEngine': ('lindoma.tts.piper_engine', 'PiperEngine'),
    'KokoroEngine': ('lindoma.tts.kokoro_engine', 'KokoroEngine'),
    'SileroEngine': ('lindoma.tts.silero_engine', 'SileroEngine'),
    'VoiceSource': ('lindoma.voices.model', 'VoiceSource'),
    'InstancePriority': ('lindoma.tts.types', 'InstancePriority'),
    'InstanceState': ('lindoma.tts.types', 'InstanceState'),
    'AudioRoute': ('lindoma.tts.types', 'AudioRoute'),
    'AudioMixResult': ('lindoma.tts.types', 'AudioMixResult'),
    'AudioMixer': ('lindoma.tts.audio_mixer', 'AudioMixer'),
    'DuckMode': ('lindoma.tts.audio_mixer', 'DuckMode'),
    'MixSlot': ('lindoma.tts.audio_mixer', 'MixSlot'),
    '_apply_volume': ('lindoma.tts.audio_utils', 'apply_volume'),
    '_mix_pcm_streams': ('lindoma.tts.audio_utils', 'mix_pcm_streams'),
    'AudioPipeline': ('lindoma.tts.audio_pipeline', 'AudioPipeline'),
    'PipelineState': ('lindoma.tts.audio_pipeline', 'PipelineState'),
    'PipelineEvent': ('lindoma.tts.audio_pipeline', 'PipelineEvent'),
    'PipelineStatus': ('lindoma.tts.audio_pipeline', 'PipelineStatus'),
    'InstanceManager': ('lindoma.tts.instance', 'InstanceManager'),
    'TTSInstance': ('lindoma.tts.instance', 'TTSInstance'),
    'InstanceConfig': ('lindoma.tts.instance', 'InstanceConfig'),
}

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


def __getattr__(name: str) -> object:
    spec = _EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module, attribute = spec
    value: object = getattr(import_module(module), attribute)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
