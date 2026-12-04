"""Audio utilities — PCM volume and mixing. No external dependencies."""

from __future__ import annotations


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
    padded = []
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
