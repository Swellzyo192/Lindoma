#!/usr/bin/env python3
"""Generate short audio previews for every voice in the community voice index.

Step B2 - preview pipeline for the voice catalog.

Reads ``src/lindoma/voices/voice_index.json`` through ``load_voice_index()``,
synthesises a ~3-5 second sample with the matching engine and writes it to
``previews/<voice_id>.wav`` as 16 kHz / 16-bit / mono WAV:

* **piper** - downloads the local ONNX model with ``download_voice()`` (skipped
  when it is already cached) and synthesises with ``synthesize()``.
* **edge** - streams the sample through ``edge_tts.Communicate()``.

Existing previews are skipped unless ``--force`` is given. Per-voice failures
(missing model, network drop, decode error) are logged and never abort the run.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import sys
from pathlib import Path

import edge_tts
import numpy as np
import soundfile

from lindoma.voices.index import VoiceMetadata, load_voice_index
from lindoma.user_paths import UserDataPaths

# --- Preview settings --------------------------------------------------------
#: Spoken once per voice; ~3-5 seconds of speech at a normal rate.
SAMPLE_TEXT = "This is a short preview of how this voice sounds."
TARGET_SAMPLE_RATE = 16000
TARGET_SAMPLE_WIDTH = 2  # bytes -> 16-bit
TARGET_CHANNELS = 1      # mono

REPO_ROOT = Path(__file__).resolve().parents[1]
PREVIEWS_DIR = REPO_ROOT / "previews"
DEFAULT_CACHE_DIR = UserDataPaths().piper_cache_dir


# --- Engine seams (unit tests patch these) ----------------------------------

def download_voice(voice_id: str, cache_dir: Path) -> Path:
    """Make sure the Piper model for ``voice_id`` exists; download it if not."""
    from lindoma.tts.piper_engine import PiperEngine

    return PiperEngine(cache_dir=cache_dir).ensure_voice(voice_id)


def synthesize(voice_id: str, text: str, cache_dir: Path) -> bytes:
    """Synthesise ``text`` with a local Piper voice; return WAV bytes."""
    from lindoma.tts.piper_engine import PiperEngine

    return PiperEngine(cache_dir=cache_dir).speak(text, voice_id)


def synthesize_edge(voice_id: str, text: str) -> bytes:
    """Synthesise ``text`` with a cloud Edge voice via ``edge_tts.Communicate``.

    The streamed MP3 is decoded to 16-bit PCM WAV with soundfile.
    """
    communicate = edge_tts.Communicate(text, voice_id)
    mp3 = asyncio.run(_collect_edge_mp3(communicate))
    if not mp3:
        raise RuntimeError("Edge TTS returned no audio data")
    return _mp3_to_wav(mp3)


async def _collect_edge_mp3(communicate) -> bytes:
    """Drain an ``edge_tts.Communicate`` stream into a single MP3 buffer."""
    chunks: list[bytes] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks)


def _mp3_to_wav(mp3_bytes: bytes) -> bytes:
    """Decode MP3 bytes to 16-bit PCM WAV via soundfile (libsndfile)."""
    data, sample_rate = soundfile.read(io.BytesIO(mp3_bytes))
    buf = io.BytesIO()
    soundfile.write(buf, data, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# --- WAV normalisation ------------------------------------------------------

def convert_to_target(wav_bytes: bytes) -> bytes:
    """Normalise arbitrary WAV bytes to 16 kHz / 16-bit / mono."""
    data, src_rate = soundfile.read(io.BytesIO(wav_bytes), dtype="float32")
    data = np.asarray(data, dtype="float32")
    if data.ndim > 1:  # downmix to mono
        data = data.mean(axis=1)
    if data.size and src_rate != TARGET_SAMPLE_RATE:
        n_out = int(round(data.size * TARGET_SAMPLE_RATE / src_rate))
        if n_out > 0:
            idx = np.arange(n_out) * (data.size - 1) / max(n_out - 1, 1)
            data = np.interp(idx, np.arange(data.size), data).astype("float32")
        else:
            data = data[:0]
    buf = io.BytesIO()
    soundfile.write(buf, data, TARGET_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# --- Per-voice generation ---------------------------------------------------

def _generate_one(
    voice: VoiceMetadata,
    previews_dir: Path,
    cache_dir: Path,
    force: bool,
    text: str,
) -> str:
    """Generate one preview; return ``written`` / ``skipped`` / ``failed``."""
    out_path = previews_dir / f"{voice.voice_id}.wav"
    if out_path.exists() and not force:
        return "skipped"
    try:
        if voice.engine == "piper":
            download_voice(voice.voice_id, cache_dir)
            wav_bytes = synthesize(voice.voice_id, text, cache_dir)
        elif voice.engine == "edge":
            wav_bytes = synthesize_edge(voice.voice_id, text)
        else:
            raise ValueError(f"unsupported engine for previews: {voice.engine!r}")
        target = convert_to_target(wav_bytes)
        previews_dir.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(target)
        return "written"
    except Exception as exc:  # noqa: BLE001 — log and keep going
        print(f"[preview] ERROR {voice.voice_id}: {exc}", file=sys.stderr)
        return "failed"


def generate_all(
    voices: list[VoiceMetadata],
    previews_dir: Path,
    cache_dir: Path,
    force: bool = False,
    text: str = SAMPLE_TEXT,
) -> dict[str, int]:
    """Generate previews for ``voices``; return written/skipped/failed counts."""
    counts = {"written": 0, "skipped": 0, "failed": 0}
    total = len(voices)
    for i, voice in enumerate(voices, 1):
        status = _generate_one(voice, previews_dir, cache_dir, force, text)
        counts[status] += 1
        print(f"[preview] ({i}/{total}) {voice.voice_id}: {status}", flush=True)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate 16 kHz audio previews for the voice catalog."
    )
    parser.add_argument("--voice", help="Generate only this voice_id.")
    parser.add_argument("--force", action="store_true", help="Regenerate existing previews.")
    args = parser.parse_args(argv)

    voices = load_voice_index()
    if args.voice:
        voices = [v for v in voices if v.voice_id == args.voice]
        if not voices:
            print(f"[preview] voice not found in index: {args.voice}", file=sys.stderr)
            return 1

    counts = generate_all(voices, PREVIEWS_DIR, DEFAULT_CACHE_DIR, force=args.force)
    print(
        f"[preview] done: {counts['written']} written, "
        f"{counts['skipped']} skipped, {counts['failed']} failed "
        f"(of {len(voices)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())