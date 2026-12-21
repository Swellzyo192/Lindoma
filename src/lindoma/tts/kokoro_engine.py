"""Kokoro TTS engine adapter — local ONNX inference via ``kokoro-onnx``.

Real engine (no longer a stub): it loads the Kokoro-82M ONNX model and the
``voices-v1.0.bin`` voice-style file from the ``thewh1teagle/kokoro-onnx``
GitHub release, runs local inference, and returns 16-bit PCM WAV bytes.

The 54 voice ids below are the REAL keys of ``voices-v1.0.bin`` (verified
against the downloaded file on 2026-12-10), not invented names. Voice gender
is the second character of the id (``f``/``m``); language comes from the first
character (``a``/``b``/``e`` = English, ``f`` = French, ``h`` = Hindi,
``i`` = Italian, ``j`` = Japanese, ``p`` = Portuguese, ``z`` = Chinese).

API facts (read from the installed ``kokoro_onnx``, not guessed):
- ``Kokoro(model_path, voices_path)`` loads the ONNX session + voice styles.
- ``create(text, voice, speed=1.0, lang='en-us', ...)`` -> ``(float32 NDArray,
  SAMPLE_RATE)``; ``voice`` may be a str key (asserted present) or a style
  array; ``speed`` must be within ``[0.5, 2.0]``.
- ``SAMPLE_RATE == 24000``.
"""

from __future__ import annotations

import io
import threading
import time
import urllib.request
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from lindoma.core.logger import get_logger

from lindoma.tts._base_types import BaseEngine
from lindoma.user_paths import UserDataPaths
from lindoma.voices.model import (
    Voice, VoiceSource, VoiceQuality, VoiceGender, VoicePreview,
)

# ---------------------------------------------------------------------------
# Model artifacts (real URLs, verified HTTP 200 on 2026-12-10)
# ---------------------------------------------------------------------------
MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/kokoro-v1.0.onnx"
)
VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/voices-v1.0.bin"
)
MODEL_FILENAME = "kokoro-v1.0.onnx"
VOICES_FILENAME = "voices-v1.0.bin"
MODEL_BYTES = 325_532_387
VOICES_BYTES = 28_214_398
LICENSE = "Apache-2.0"

# Kokoro-82M output sample rate (kokoro_onnx.SAMPLE_RATE).
SAMPLE_RATE = 24000
# create() asserts speed is within this range.
MIN_SPEED, MAX_SPEED = 0.5, 2.0

# The 54 REAL voice ids — exact keys of voices-v1.0.bin (sorted), verified
# against the downloaded file on 2026-12-10. Do not invent ids.
KOKORO_VOICE_IDS: tuple[str, ...] = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma",
    "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis", "ef_dora", "em_alex", "em_santa", "ff_siwis", "hf_alpha",
    "hf_beta", "hm_omega", "hm_psi", "if_sara", "im_nicola", "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo", "pf_dora",
    "pm_alex", "pm_santa", "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi", "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang",
)

# First character of a voice id -> (language, accent).
_KOKORO_LANG: dict[str, tuple[str, Optional[str]]] = {
    "a": ("en", "us"),
    "b": ("en", "gb"),
    "e": ("es", None),
    "f": ("fr", None),
    "h": ("hi", None),
    "i": ("it", None),
    "j": ("ja", None),
    "p": ("pt", "br"),
    "z": ("zh", None),
}

# Voice id prefix -> espeak language code passed to Kokoro.create(lang=...).
_KOKORO_ESPEAK_LANG: dict[str, str] = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi",
    "i": "it", "j": "ja", "p": "pt-br", "z": "zh",
}


def kokoro_lang(voice_id: str) -> str:
    """Return the espeak language code for a Kokoro voice id."""
    return _KOKORO_ESPEAK_LANG.get(voice_id[:1], "en-us")


def kokoro_language(voice_id: str) -> tuple[str, Optional[str]]:
    """Return ``(language, accent)`` for a Kokoro voice id."""
    return _KOKORO_LANG.get(voice_id[:1], ("en", "us"))


def load_kokoro_voice_ids(voices_path: Path | str) -> list[str]:
    """Read the REAL voice ids from a ``voices-v1.0.bin`` file.

    Used by the live run / cross-check tests; falls back to the hardcoded
    :data:`KOKORO_VOICE_IDS` when the file is absent.
    """
    p = Path(voices_path)
    if not p.exists():
        return list(KOKORO_VOICE_IDS)
    try:
        voices = np.load(p)
        return sorted(voices.keys())
    except Exception:
        return list(KOKORO_VOICE_IDS)


def _kokoro_display_name(voice_id: str) -> str:
    """Human-readable name for a voice id, e.g. ``af_heart`` -> ``Heart``."""
    part = voice_id.split("_", 1)[-1]
    return part.replace("_", " ").strip().title()


def _build_kokoro_voice(voice_id: str, is_local: bool) -> Voice:
    """Build a :class:`Voice` for a real Kokoro voice id."""
    language, accent = kokoro_language(voice_id)
    gender = VoiceGender.FEMALE if voice_id[1] == "f" else VoiceGender.MALE
    quality = VoiceQuality.HIGH  # Kokoro-82M is a single high-quality model.
    return Voice(
        id=voice_id,
        name=_kokoro_display_name(voice_id),
        source=VoiceSource.KOKORO,
        language=language,
        language_name=language,
        quality=quality,
        gender=gender,
        accent=accent,
        is_local=is_local,
        download_size_mb=0.0,  # shared model, downloaded once — not per voice
        tags=[quality.value, gender.value, "neural"],
    )


# Catalog view of the real Kokoro voices (is_local=False until the model lands).
KOKORO_VOICES: list[Voice] = [_build_kokoro_voice(vid, False) for vid in KOKORO_VOICE_IDS]


class KokoroEngine(BaseEngine):
    """Adapter for Kokoro-82M TTS (local ONNX inference via ``kokoro-onnx``)."""

    def __init__(self, cache_dir: Path | str | None = None):
        self._cache_dir = Path(cache_dir) if cache_dir else self._default_cache()
        self._engine = None  # lazily created kokoro_onnx.Kokoro
        self._load_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Engine metadata
    # ------------------------------------------------------------------
    @property
    def id(self) -> str:
        return "kokoro"

    @property
    def name(self) -> str:
        return "Kokoro (local)"

    @property
    def is_cloud(self) -> bool:
        return False

    @property
    def cpu_impact(self) -> str:
        return "medium"

    @property
    def ram_impact_mb(self) -> int:
        return 800

    # ------------------------------------------------------------------
    # Cache / model files
    # ------------------------------------------------------------------
    def _default_cache(self) -> Path:
        # Default Kokoro cache dir (via the active user-data paths object).
        from lindoma.user_paths import current
        cache = current().kokoro_cache_dir
        cache.mkdir(parents=True, exist_ok=True)
        return cache

    def _model_path(self) -> Path:
        return self._cache_dir / MODEL_FILENAME

    def _voices_path(self) -> Path:
        return self._cache_dir / VOICES_FILENAME

    def _is_model_downloaded(self, voice_id: Optional[str] = None) -> bool:
        """True when both the ONNX model and the voices file are present.

        The model is shared across all voices, so ``voice_id`` is accepted for
        API compatibility but does not change the result.
        """
        return self._model_path().exists() and self._voices_path().exists()

    @staticmethod
    def _download(url: str, dest: Path) -> None:
        """Download ``url`` to ``dest`` atomically (via a ``.part`` file).

        Logged as a voice_download_* trio so a stalled Kokoro model fetch shows
        up in the same place as a Piper voice fetch.
        """
        log = get_logger("kokoro")
        voice_id = dest.name
        log.voice_download_started(voice_id=voice_id)
        started = time.perf_counter()
        written = 0
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with urllib.request.urlopen(url) as resp, open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
            tmp.replace(dest)
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            log.voice_download_failed(
                voice_id=voice_id, error_type=type(exc).__name__, bytes_written=written
            )
            raise
        log.voice_download_completed(
            voice_id=voice_id,
            bytes_written=written,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

    def ensure_model(self) -> tuple[Path, Path]:
        """Download the ONNX model + voices file if missing; return both paths."""
        model_path = self._model_path()
        voices_path = self._voices_path()
        if not model_path.exists():
            self._download(MODEL_URL, model_path)
        if not voices_path.exists():
            self._download(VOICES_URL, voices_path)
        return model_path, voices_path

    def ensure_voice(self, voice_id: Optional[str] = None) -> None:
        """Ensure the shared model + voices file are present.

        Kokoro uses one shared ONNX model for every voice, so ``voice_id`` is
        accepted for API compatibility with the Piper/Edge engines (the runtime
        calls ``engine.ensure_voice(voice_id)``) but does not change what gets
        downloaded.
        """
        self.ensure_model()

    def _ensure_engine(self):
        """Lazily load (and memoize) the ``kokoro_onnx.Kokoro`` instance."""
        if self._engine is not None:
            return self._engine
        with self._load_lock:
            if self._engine is not None:
                return self._engine
            model_path, voices_path = self.ensure_model()
            from kokoro_onnx import Kokoro
            self._engine = Kokoro(str(model_path), str(voices_path))
            return self._engine

    # ------------------------------------------------------------------
    # Voices
    # ------------------------------------------------------------------
    def list_voices(self) -> list[Voice]:
        """List the real Kokoro voices (54), flagged with model presence."""
        is_local = self._is_model_downloaded()
        return [_build_kokoro_voice(vid, is_local) for vid in KOKORO_VOICE_IDS]

    # ------------------------------------------------------------------
    # Synthesis
    # ------------------------------------------------------------------
    def _synthesize_wav(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Run local Kokoro inference and wrap the PCM output in a WAV container."""
        if speed <= 0:
            raise ValueError(f"speed must be positive, got {speed}")
        speed = max(MIN_SPEED, min(MAX_SPEED, speed))

        engine = self._ensure_engine()
        available = engine.get_voices()
        if voice_id not in available:
            raise ValueError(
                f"Kokoro voice '{voice_id}' not found. Available: {available}"
            )

        audio, sr = engine.create(
            text, voice=voice_id, speed=speed, lang=kokoro_lang(voice_id)
        )
        # audio is float32 in [-1, 1] -> 16-bit PCM, mono.
        pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0) * 32767.0).astype(np.int16)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sr)
            wav.writeframes(pcm.tobytes())
        return buf.getvalue()

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech and return WAV bytes (16-bit PCM, 24 kHz mono)."""
        return self._synthesize_wav(text, voice_id, speed)

    def generate_file(
        self,
        text: str,
        voice_id: str,
        output_path: Path | str,
        speed: float = 1.0,
    ) -> Path:
        """Generate speech to a WAV file."""
        audio = self._synthesize_wav(text, voice_id, speed)
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(audio)
        return output_path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a short preview clip."""
        audio = self.speak(sample_text[:30], voice_id)
        with wave.open(io.BytesIO(audio)) as wav:
            duration_ms = int(wav.getnframes() * 1000 / wav.getframerate())
        return VoicePreview(
            voice_id=voice_id,
            audio_data=audio,
            duration_ms=duration_ms,
            engine="kokoro",
        )