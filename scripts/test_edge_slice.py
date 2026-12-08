"""
ШАГ 4 — edge-tts slice: real voice catalog -> MP3 -> WAV -> sound.

Run from the repo root:

    python scripts/test_edge_slice.py [--voice ru-RU-SvetlanaNeural]
                                      [--text "..."] [--speed 1.0]

Script:
1. Fetches the real Edge TTS voice list (edge_tts.list_voices, disk-cached).
2. Synthesizes a Russian phrase: MP3 -> 16-bit PCM WAV via soundfile, timed.
3. Plays the WAV through sounddevice (blocking).
4. On a network error, falls back to Piper with the same phrase.

Exit codes: 0 = OK, 2 = audio output unavailable (synthesis itself is fine).
"""

from __future__ import annotations

import argparse
import io
import sys
import tempfile
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voxforge.tts.edge_engine import EdgeTTSEngine  # noqa: E402

DEFAULT_VOICE = "ru-RU-SvetlanaNeural"
TEST_TEXT = "Привет! Это тест движка Edge TTS в VoxForge"

# Network-ish errors that should trigger the Piper fallback.
try:
    import aiohttp

    _NETWORK_ERRORS: tuple[type[BaseException], ...] = (OSError, aiohttp.ClientError)
except ImportError:  # aiohttp is an edge-tts dependency; be defensive
    _NETWORK_ERRORS = (OSError,)
try:
    from edge_tts.exceptions import EdgeTTSException

    _NETWORK_ERRORS = _NETWORK_ERRORS + (EdgeTTSException,)
except ImportError:  # pragma: no cover
    pass


def log(tag: str, text: str) -> None:
    print(f"[{tag}] {text}", flush=True)


def play_wav(wav_bytes: bytes) -> None:
    """Decode WAV bytes and play them on the default output device (blocking)."""
    import sounddevice as sd
    import soundfile as sf

    data, sample_rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    sd.play(data, sample_rate)
    sd.wait()


def describe_wav(wav_bytes: bytes) -> str:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        dur = w.getnframes() / w.getframerate()
        return (
            f"{dur:.2f}s, {w.getframerate()} Hz, {w.getnchannels()} ch, "
            f"{w.getsampwidth() * 8} bit"
        )


def run_edge(args: argparse.Namespace) -> int:
    engine = EdgeTTSEngine()
    log("edge", f"engine={engine.id} name={engine.name} cloud={engine.is_cloud}")

    t0 = time.perf_counter()
    voices = engine.list_voices()
    log("edge", f"voices: {len(voices)} in {time.perf_counter() - t0:.2f}s")

    voice_id = args.voice
    if not voice_id:
        ru = [v for v in voices if v.language == "ru"]
        if not ru:
            raise SystemExit("No Russian voices in the Edge TTS catalog")
        voice_id = ru[0].id
    log("edge", f"voice: {voice_id} speed={args.speed}")

    t1 = time.perf_counter()
    wav = engine.speak(args.text, voice_id, speed=args.speed)
    t2 = time.perf_counter()
    log("edge", f"synth: {t2 - t1:.2f}s ({len(wav)} bytes WAV)")
    log("edge", f"wav: {describe_wav(wav)}")

    out = Path(tempfile.gettempdir()) / "voxforge_edge_slice.wav"
    out.write_bytes(wav)

    t3 = time.perf_counter()
    try:
        play_wav(wav)
    except Exception as exc:  # noqa: BLE001 — no audio device, etc.
        log("audio", f"playback unavailable: {exc} (file: {out})")
        return 2
    log("audio", f"play: {time.perf_counter() - t3:.2f}s")
    log("done", "edge slice OK")
    return 0


def run_piper_fallback(args: argparse.Namespace) -> int:
    """Minimal Piper fallback for network errors."""
    from voxforge.tts.piper_engine import PiperEngine

    engine = PiperEngine()
    voices = engine.list_voices()
    ru = [v for v in voices if v.language == "ru"]
    pool = ru or voices
    local = [v for v in pool if v.is_local]
    voice = (local or pool)[0]
    log("piper", f"voice: {voice.id} (local={voice.is_local})")

    t0 = time.perf_counter()
    engine.ensure_voice(voice.id)
    log("piper", f"model ready in {time.perf_counter() - t0:.2f}s")

    t1 = time.perf_counter()
    wav = engine.speak(args.text, voice.id, speed=args.speed)
    log("piper", f"synth: {time.perf_counter() - t1:.2f}s ({len(wav)} bytes WAV)")

    try:
        play_wav(wav)
    except Exception as exc:  # noqa: BLE001
        log("audio", f"playback unavailable: {exc}")
        return 2
    log("done", "piper fallback OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Edge TTS vertical slice")
    parser.add_argument(
        "--voice", default=None,
        help="Edge voice ShortName (default: first Russian voice)",
    )
    parser.add_argument("--text", default=TEST_TEXT)
    parser.add_argument("--speed", type=float, default=1.0, help="speech speed (1.0 = normal)")
    args = parser.parse_args()

    try:
        return run_edge(args)
    except _NETWORK_ERRORS as exc:
        log("edge", f"network error: {type(exc).__name__}: {exc}")
        log("edge", "falling back to Piper...")
        return run_piper_fallback(args)


if __name__ == "__main__":
    raise SystemExit(main())