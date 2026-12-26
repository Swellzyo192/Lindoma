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

import hashlib
import io
import tempfile
import threading
import time
import wave
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np

from lindoma.core.logger import get_logger
from lindoma.core.model_transport import (
    KOKORO_ORIGINS,
    DownloadError,
    checked_cache_path,
    publish_pair,
    stream_artifact,
)
from lindoma.hardware import onnx_backend as hw
from lindoma.tts import kokoro_ru
from lindoma.tts._base_types import BaseEngine
from lindoma.tts.errors import KokoroModelNotReady
from lindoma.user_paths import UserDataPaths
from lindoma.voices.kokoro_ru_catalog import RU_NAMES
from lindoma.voices.model import (
    Voice,
    VoiceGender,
    VoicePreview,
    VoiceQuality,
    VoiceSource,
)

# ---------------------------------------------------------------------------
# Model artifacts (real URLs, verified HTTP 200 on 2026-12-10)
# ---------------------------------------------------------------------------
MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/kokoro-v1.0.onnx"
)
VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
)
MODEL_FILENAME = "kokoro-v1.0.onnx"
VOICES_FILENAME = "voices-v1.0.bin"
MODEL_BYTES = 325_532_387
VOICES_BYTES = 28_214_398
# Independently corroborated pins for these exact v1.0 release URLs; not
# upstream signatures. See docs/kokoro-integrity.md.
MODEL_SHA256 = "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
VOICES_SHA256 = "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
_DOWNLOAD_LOCK = threading.Lock()

LICENSE = "Apache-2.0"

# Kokoro-82M output sample rate (kokoro_onnx.SAMPLE_RATE).
SAMPLE_RATE = 24000
# create() asserts speed is within this range.
MIN_SPEED, MAX_SPEED = 0.5, 2.0

# The 54 REAL voice ids — exact keys of voices-v1.0.bin (sorted), verified
# against the downloaded file on 2026-12-10. Do not invent ids.
KOKORO_VOICE_IDS: tuple[str, ...] = (
    "af_alloy",
    "af_aoede",
    "af_bella",
    "af_heart",
    "af_jessica",
    "af_kore",
    "af_nicole",
    "af_nova",
    "af_river",
    "af_sarah",
    "af_sky",
    "am_adam",
    "am_echo",
    "am_eric",
    "am_fenrir",
    "am_liam",
    "am_michael",
    "am_onyx",
    "am_puck",
    "am_santa",
    "bf_alice",
    "bf_emma",
    "bf_isabella",
    "bf_lily",
    "bm_daniel",
    "bm_fable",
    "bm_george",
    "bm_lewis",
    "ef_dora",
    "em_alex",
    "em_santa",
    "ff_siwis",
    "hf_alpha",
    "hf_beta",
    "hm_omega",
    "hm_psi",
    "if_sara",
    "im_nicola",
    "jf_alpha",
    "jf_gongitsune",
    "jf_nezumi",
    "jf_tebukuro",
    "jm_kumo",
    "pf_dora",
    "pm_alex",
    "pm_santa",
    "zf_xiaobei",
    "zf_xiaoni",
    "zf_xiaoxiao",
    "zf_xiaoyi",
    "zm_yunjian",
    "zm_yunxi",
    "zm_yunxia",
    "zm_yunyang",
)

# First character of a voice id -> (language, accent).
_KOKORO_LANG: dict[str, tuple[str, str | None]] = {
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
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-br",
    "z": "zh",
}


def kokoro_lang(voice_id: str) -> str:
    """Return the espeak language code for a Kokoro voice id."""
    return _KOKORO_ESPEAK_LANG.get(voice_id[:1], "en-us")


def kokoro_language(voice_id: str) -> tuple[str, str | None]:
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
        from lindoma.tts.custom_kokoro import verify_cached_styles

        return sorted(verify_cached_styles(p))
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


def _check_styles_archive(path: Path) -> None:
    """Check that the styles archive contains bounded NumPy data members."""
    from lindoma.tts.custom_kokoro import verify_cached_styles

    try:
        if verify_cached_styles(path) != set(KOKORO_VOICE_IDS):
            raise ValueError("Unexpected voice IDs")
    except (ValueError, EOFError, zipfile.BadZipFile, OSError) as exc:
        raise DownloadError("Invalid Kokoro NumPy styles") from exc


def _verify_pair(model, voices):
    from lindoma.core.standalone_onnx import validate

    for path, size, expected in (
        (model, MODEL_BYTES, MODEL_SHA256),
        (voices, VOICES_BYTES, VOICES_SHA256),
    ):
        if path.stat().st_size != size:
            raise DownloadError("Kokoro asset size mismatch")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise DownloadError("Kokoro asset SHA-256 mismatch")
    validate(model, engine="kokoro", pinned_kokoro=True)
    _check_styles_archive(voices)


def _identity(paths):
    stats = [p.stat() for p in paths]
    return tuple((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) for s in stats)


@lru_cache(maxsize=8)
def _verified_readiness(paths, identity, pins):
    # Share expensive checks across registry, catalog and runtime instances.
    # An exception is never cached. Native session creation rehashes regardless.
    _verify_pair(*paths)
    if _identity(paths) != identity:
        raise DownloadError("Kokoro assets changed during verification")
    return True


class KokoroEngine(BaseEngine):
    """Adapter for Kokoro-82M TTS (local ONNX inference via ``kokoro-onnx``)."""

    def __init__(self, cache_dir: Path | str | None = None):
        self._cache_dir = Path(cache_dir) if cache_dir else self._default_cache()
        self._device_key = None
        self._engine = None  # lazily created kokoro_onnx.Kokoro
        self._ru = kokoro_ru.Runtime()
        self._custom_session = (None, None)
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
        return checked_cache_path(self._cache_dir, MODEL_FILENAME)

    def _voices_path(self) -> Path:
        return checked_cache_path(self._cache_dir, VOICES_FILENAME)

    def _is_model_downloaded(self, voice_id: str | None = None) -> bool:
        """True only for a complete, size-matching model and styles pair."""
        if voice_id in kokoro_ru.VOICE_IDS:
            return kokoro_ru.ready(self._cache_dir, voice_id)
        if voice_id and voice_id.startswith("userkokoro-"):
            from lindoma.tts.custom_kokoro import resolve

            try:
                resolve(voice_id, self._cache_dir)
                return True
            except (OSError, ValueError):
                return False
        try:
            paths = (self._model_path(), self._voices_path())
            for path, size in ((paths[0], MODEL_BYTES), (paths[1], VOICES_BYTES)):
                if path.stat().st_size != size:
                    return False
            return True
        except (OSError, ValueError):
            return False

    def is_ready(self) -> bool:
        try:
            paths = (self._model_path(), self._voices_path())
            _verified_readiness(
                paths, _identity(paths), (MODEL_SHA256, VOICES_SHA256, MODEL_BYTES, VOICES_BYTES)
            )
            return True
        except (OSError, ValueError, DownloadError):
            return False

    def ensure_model(self, *, on_progress=None, check_cancelled=None) -> tuple[Path, Path]:
        """Download the trusted ONNX/styling pair before changing the cache."""
        model_path, voices_path = self._model_path(), self._voices_path()
        with _DOWNLOAD_LOCK:
            if self.is_ready():
                return model_path, voices_path

            log = get_logger("kokoro")
            voice_id = MODEL_FILENAME
            log.voice_download_started(voice_id=voice_id)
            started = time.perf_counter()
            written = 0
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            try:
                with tempfile.TemporaryDirectory(
                    prefix=".kokoro-download-",
                    dir=self._cache_dir,
                ) as work:
                    model = Path(work) / MODEL_FILENAME
                    voices = Path(work) / VOICES_FILENAME

                    def progress(_percent, mib, _total):
                        if on_progress is not None:
                            size = (MODEL_BYTES + VOICES_BYTES) / (1024 * 1024)
                            done = written / (1024 * 1024) + mib
                            on_progress(100 * done / size, done, size)

                    written += stream_artifact(
                        MODEL_URL,
                        model,
                        origins=KOKORO_ORIGINS,
                        expected_size=MODEL_BYTES,
                        expected_sha256=MODEL_SHA256,
                        on_progress=progress,
                        check_cancelled=check_cancelled,
                    )
                    written += stream_artifact(
                        VOICES_URL,
                        voices,
                        origins=KOKORO_ORIGINS,
                        expected_size=VOICES_BYTES,
                        expected_sha256=VOICES_SHA256,
                        on_progress=progress,
                        check_cancelled=check_cancelled,
                    )
                    _verify_pair(model, voices)
                    if check_cancelled is not None:
                        check_cancelled()
                    publish_pair(voices, model, voices_path, model_path)
            except Exception as exc:
                log.voice_download_failed(
                    voice_id=voice_id, error_type=type(exc).__name__, bytes_written=written
                )
                raise
            log.voice_download_completed(
                voice_id=voice_id,
                bytes_written=written,
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )
        return model_path, voices_path

    def ensure_voice(self, voice_id: str | None = None) -> None:
        """Ensure the shared assets, rejecting unknown voice IDs before a fetch."""
        if voice_id in kokoro_ru.VOICE_IDS:
            if not kokoro_ru.ready(self._cache_dir, voice_id):
                raise KokoroModelNotReady("Установите голос Kokoro-RU в каталоге голосов")
            return
        if voice_id and voice_id.startswith("userkokoro-"):
            from lindoma.tts.custom_kokoro import resolve

            resolve(voice_id, self._cache_dir)
            return
        if voice_id is not None and voice_id not in KOKORO_VOICE_IDS:
            raise ValueError(f"Unknown Kokoro voice: {voice_id!r}")
        if not self.is_ready():
            raise KokoroModelNotReady("Установите общий пакет Kokoro в каталоге голосов")

    def _ensure_engine(self):
        """Lazily load (and memoize) the ``kokoro_onnx.Kokoro`` instance."""
        with self._load_lock:
            self.ensure_voice()
            plan = hw.plan_for("kokoro")
            if self._engine is not None and self._device_key == hw.key(plan):
                return self._engine
            model_path, voices_path = self._model_path(), self._voices_path()
            _verify_pair(model_path, voices_path)  # unconditional at native session boundary
            from kokoro_onnx import Kokoro

            self._engine = Kokoro.from_session(
                hw.create_session(str(model_path), plan), str(voices_path)
            )
            self._device_key = hw.key(plan)
            return self._engine

    # ------------------------------------------------------------------
    # Voices
    # ------------------------------------------------------------------
    def list_voices(self) -> list[Voice]:
        """List the real Kokoro voices (54), flagged with model presence."""
        is_local = self._is_model_downloaded()
        from lindoma.tts.custom_kokoro import list_custom_voices

        return (
            [_build_kokoro_voice(vid, is_local) for vid in KOKORO_VOICE_IDS]
            + [
                Voice(
                    id=vid,
                    name=RU_NAMES[vid][0],
                    source=VoiceSource.KOKORO,
                    language="ru",
                    language_name="Русский",
                    quality=VoiceQuality.HIGH,
                    gender=VoiceGender.MALE if vid.endswith("_dima") else VoiceGender.FEMALE,
                    is_local=kokoro_ru.ready(self._cache_dir, vid),
                    tags=["OpenRAIL", "local", "experimental"],
                )
                for vid in kokoro_ru.VOICE_IDS
            ]
            + list_custom_voices(self._cache_dir)
        )

    # ------------------------------------------------------------------
    # Synthesis
    # ------------------------------------------------------------------
    def _synthesize_wav(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Run local Kokoro inference and wrap the PCM output in a WAV container."""
        if speed <= 0:
            raise ValueError(f"speed must be positive, got {speed}")
        speed = max(MIN_SPEED, min(MAX_SPEED, speed))
        if voice_id in kokoro_ru.VOICE_IDS:
            self.ensure_voice(voice_id)
            from lindoma.tts.accent_config import AccentNotReadyError

            try:
                return self._ru.wav(self._cache_dir, voice_id, text, speed)
            except AccentNotReadyError:
                raise KokoroModelNotReady(
                    "Selected Kokoro-RU accent frontend is unavailable. Check stress settings."
                ) from None
        if voice_id.startswith("userkokoro-"):
            from lindoma.core.standalone_onnx import validate
            from lindoma.tts.custom_kokoro import _hash, resolve, verify_cached_styles

            model, styles, voice_id = resolve(voice_id, self._cache_dir)
            with self._load_lock:
                # A session owns already loaded data; file changes trigger a fresh
                # digest and validation, never trusting a stale session identity.
                plan = hw.plan_for("kokoro")
                identity = (
                    hw.key(plan),
                    model,
                    model.stat().st_mtime_ns,
                    styles.stat().st_mtime_ns,
                    model.stat().st_size,
                    styles.stat().st_size,
                    model.stat().st_ctime_ns,
                    styles.stat().st_ctime_ns,
                )
                if self._custom_session[0] != identity:
                    mh = _hash(model)
                    digest = hashlib.sha256((mh + _hash(styles)).encode("ascii")).hexdigest()
                    if digest != model.parent.name:
                        raise ValueError("Corrupt Kokoro files")
                    validate(model, engine="kokoro", pinned_kokoro=(mh == MODEL_SHA256))
                    verify_cached_styles(styles)
                    from kokoro_onnx import Kokoro

                    self._custom_session = (
                        identity,
                        Kokoro.from_session(hw.create_session(str(model), plan), str(styles)),
                    )
                engine = self._custom_session[1]
        else:
            if voice_id not in KOKORO_VOICE_IDS:
                raise ValueError(f"Unknown Kokoro voice: {voice_id!r}")
            engine = self._ensure_engine()
        available = engine.get_voices()
        if voice_id not in available:
            raise ValueError(f"Kokoro voice '{voice_id}' not found. Available: {available}")

        audio, sr = engine.create(text, voice=voice_id, speed=speed, lang=kokoro_lang(voice_id))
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
