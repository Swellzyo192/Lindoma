"""Audio utilities — PCM volume and mixing. No external dependencies."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


def apply_volume(audio: bytes, volume: float) -> bytes:
    """Apply volume scaling to raw PCM bytes (16-bit signed LE)."""
    if abs(volume - 1.0) < 1e-6:
        return audio
    volume = max(0.0, min(1.0, volume))
    samples = len(audio) // 2
    if samples == 0:
        return audio
    result = bytearray(samples * 2)
    for i in range(samples):
        val = int.from_bytes(audio[i*2:(i+1)*2], 'little', signed=True)
        scaled = int(val * volume)
        scaled = max(-32768, min(32767, scaled))
        result[i*2:(i+1)*2] = scaled.to_bytes(2, 'little', signed=True)
    return bytes(result)


def mix_pcm_streams(audio_streams: list[tuple[bytes, float]]) -> bytes:
    """Mix multiple PCM audio streams by summing and clamping."""
    if not audio_streams:
        return b""
    if len(audio_streams) == 1:
        audio, vol = audio_streams[0]
        return apply_volume(audio, vol)

    max_len = max(len(a) for a, _ in audio_streams)
    padded: list[tuple[bytes, float]] = []
    for audio, vol in audio_streams:
        if len(audio) < max_len:
            audio = audio + b"\x00" * (max_len - len(audio))
        padded.append((audio, vol))

    samples = max_len // 2
    result = bytearray(max_len)
    for i in range(samples):
        accumulator = 0
        for audio, vol in padded:
            val = int.from_bytes(audio[i*2:(i+1)*2], 'little', signed=True)
            accumulator += int(val * vol)
        accumulator = max(-32768, min(32767, accumulator))
        result[i*2:(i+1)*2] = accumulator.to_bytes(2, 'little', signed=True)
    return bytes(result)


def _is_wav(audio: bytes) -> bool:
    return len(audio) >= 12 and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"


def _encode_wav(samples: NDArray[np.float64], sample_rate: int) -> bytes:
    import io
    import wave

    import numpy as np

    pcm = np.clip(samples, -32768, 32767).astype("<i2").tobytes()
    with io.BytesIO() as output:
        with wave.open(output, "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(sample_rate)
            stream.writeframes(pcm)
        return output.getvalue()


def _decode_wav(audio: bytes) -> tuple[NDArray[np.float64], int]:
    """Read the built-in engines' 16-bit WAV outputs as mono float samples."""
    import io
    import wave

    import numpy as np

    with wave.open(io.BytesIO(audio), "rb") as stream:
        if stream.getsampwidth() != 2:
            raise ValueError("TTS mixing requires 16-bit PCM WAV")
        pcm = stream.readframes(stream.getnframes())
        channels = stream.getnchannels()
        samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, channels)
        return samples.astype(np.float64).mean(axis=1), stream.getframerate()


def apply_audio_volume(audio: bytes, volume: float) -> bytes:
    """Scale frames, preserving the WAV container; raw PCM remains supported."""
    if not _is_wav(audio):
        return apply_volume(audio, volume)
    if abs(volume - 1.0) < 1e-6:
        return audio
    samples, sample_rate = _decode_wav(audio)
    return _encode_wav(samples * max(0.0, min(1.0, volume)), sample_rate)


def mix_audio_streams(audio_streams: list[tuple[bytes, float]]) -> bytes:
    """Mix WAV as mono at the highest input rate; keep raw-PCM-only callers."""
    import numpy as np

    streams = [(audio, gain) for audio, gain in audio_streams if audio]
    if not any(_is_wav(audio) for audio, _ in streams):
        return mix_pcm_streams(streams)
    if len(streams) == 1:
        return apply_audio_volume(*streams[0])

    decoded: list[tuple[NDArray[np.float64], int | None, float]] = []
    for audio, gain in streams:
        if _is_wav(audio):
            samples, rate = _decode_wav(audio)
        else:
            samples = np.frombuffer(audio[: len(audio) // 2 * 2], dtype="<i2").astype(np.float64)
            rate = None  # legacy raw PCM has no metadata; use the mix rate
        decoded.append((samples, rate, gain))

    sample_rate = max(rate for _, rate, _ in decoded if rate is not None)
    normalized: list[NDArray[np.float64]] = []
    for samples, rate, gain in decoded:
        if rate and rate != sample_rate and len(samples):
            frames = max(1, round(len(samples) * sample_rate / rate))
            samples = np.interp(np.arange(frames) * (rate / sample_rate),
                                np.arange(len(samples)), samples)
        normalized.append(samples * max(0.0, min(1.0, gain)))
    mixed = np.zeros(max(map(len, normalized)), dtype=np.float64)
    for samples in normalized:
        mixed[:len(samples)] += samples
    return _encode_wav(mixed, sample_rate)
