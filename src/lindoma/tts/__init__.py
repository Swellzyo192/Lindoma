"""Public TTS exports. Import optional backends only when requested."""

from importlib import import_module

_EXPORTS = {
    "BaseEngine": ("lindoma.tts._base_types", "BaseEngine"),
    "TTSEngine": ("lindoma.tts._base_types", "TTSEngine"),
    "EdgeTTSEngine": ("lindoma.tts.edge_engine", "EdgeTTSEngine"),
    "PiperEngine": ("lindoma.tts.piper_engine", "PiperEngine"),
    "KokoroEngine": ("lindoma.tts.kokoro_engine", "KokoroEngine"),
    "SileroEngine": ("lindoma.tts.silero_engine", "SileroEngine"),
    "VoiceSource": ("lindoma.voices.model", "VoiceSource"),
    "InstancePriority": ("lindoma.tts.types", "InstancePriority"),
    "InstanceState": ("lindoma.tts.types", "InstanceState"),
    "AudioRoute": ("lindoma.tts.types", "AudioRoute"),
    "AudioMixResult": ("lindoma.tts.types", "AudioMixResult"),
    "AudioMixer": ("lindoma.tts.audio_mixer", "AudioMixer"),
    "DuckMode": ("lindoma.tts.audio_mixer", "DuckMode"),
    "MixSlot": ("lindoma.tts.audio_mixer", "MixSlot"),
    "_apply_volume": ("lindoma.tts.audio_utils", "apply_volume"),
    "_mix_pcm_streams": ("lindoma.tts.audio_utils", "mix_pcm_streams"),
    "AudioPipeline": ("lindoma.tts.audio_pipeline", "AudioPipeline"),
    "PipelineState": ("lindoma.tts.audio_pipeline", "PipelineState"),
    "PipelineEvent": ("lindoma.tts.audio_pipeline", "PipelineEvent"),
    "PipelineStatus": ("lindoma.tts.audio_pipeline", "PipelineStatus"),
    "InstanceManager": ("lindoma.tts.instance", "InstanceManager"),
    "TTSInstance": ("lindoma.tts.instance", "TTSInstance"),
    "InstanceConfig": ("lindoma.tts.instance", "InstanceConfig"),
}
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


def __getattr__(name):
    spec = _EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module, attribute = spec
    value = getattr(import_module(module), attribute)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_EXPORTS))
