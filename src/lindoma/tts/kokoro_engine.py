"""Kokoro voices on this computer, through ``kokoro-onnx``.

The first letter of a voice id gives the language, the second one the gender.
"""

from __future__ import annotations

import io
import threading
import wave
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from lindoma.core import voice_downloader
from lindoma.core.community_voices import kokoro_model_path, style_path
from lindoma.core.model_transport import KOKORO_ORIGINS, looks_installed, matches_digest
from lindoma.core.own_kokoro import KOKORO_LANGUAGES, has_files, installed_voices, uses_package
from lindoma.core.voice_files import all_match, file_path, install_files
from lindoma.core.voice_pins import KOKORO_MODEL, KOKORO_STYLES
from lindoma.tts._base_types import BaseEngine
from lindoma.voices.model import (
    Voice,
    VoiceGender,
    VoiceQuality,
    VoiceSource,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from kokoro_onnx import Kokoro
    from numpy.typing import NDArray

    from lindoma.core.community_voices import CommunityVoice
    from lindoma.core.voice_downloader import ProgressCallback

LICENSE = "Apache-2.0"

SAMPLE_RATE = 24000
# Kokoro.create() refuses any other speed.
MIN_SPEED, MAX_SPEED = 0.5, 2.0

# The keys of voices-v1.0.bin.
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

# First letter of a voice id -> (language, accent).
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


def kokoro_lang(voice_id: str) -> str:
    """Return the espeak language code for a Kokoro voice id."""
    return KOKORO_LANGUAGES.get(voice_id[:1], "en-us")


def kokoro_language(voice_id: str) -> tuple[str, str | None]:
    """Return ``(language, accent)`` for a Kokoro voice id."""
    return _KOKORO_LANG.get(voice_id[:1], ("en", "us"))


def _kokoro_display_name(voice_id: str) -> str:
    """Human-readable name for a voice id, e.g. ``af_heart`` -> ``Heart``."""
    part = voice_id.split("_", 1)[-1]
    return part.replace("_", " ").strip().title()


def _build_kokoro_voice(voice_id: str, is_local: bool) -> Voice:
    """Build a :class:`Voice` for a real Kokoro voice id."""
    language, accent = kokoro_language(voice_id)
    gender = VoiceGender.FEMALE if voice_id[1] == "f" else VoiceGender.MALE
    quality = VoiceQuality.HIGH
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
        download_size_mb=0.0,  # the package is shared
        tags=[quality.value, gender.value, "neural"],
    )


def _build_own_voice(voice: CommunityVoice) -> Voice:
    return Voice(
        id=voice.id,
        name=voice.name,
        source=VoiceSource.KOKORO,
        language=voice.language,
        language_name=voice.language,
        quality=VoiceQuality.HIGH,
        gender=VoiceGender.NEUTRAL,
        is_local=True,
    )


KOKORO_VOICES: list[Voice] = [_build_kokoro_voice(vid, False) for vid in KOKORO_VOICE_IDS]


def to_pcm(audio: NDArray[np.float32]) -> bytes:
    """Convert samples in [-1, 1] to 16-bit PCM."""
    return (np.minimum(np.maximum(audio, -1.0), 1.0) * 32767.0).astype(np.int16).tobytes()


def pcm_wav(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap mono 16-bit PCM into a WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


_NOT_READY = "Установите общий пакет Kokoro в каталоге голосов."
_DAMAGED = "Файлы голоса повреждены или удалены. Добавьте голос ещё раз в окне «Свои голоса»."


class KokoroModelNotReady(FileNotFoundError):
    """Explicit installation is required before requesting synthesis."""


class KokoroEngine(BaseEngine):
    """Adapter for Kokoro-82M TTS (local ONNX inference via ``kokoro-onnx``)."""

    def __init__(self, cache_dir: Path | str | None = None):
        self._cache_dir = Path(cache_dir) if cache_dir else self._default_cache()
        self._loaded: tuple[str, Kokoro] | None = None  # with the SHA-256 of the model
        self._load_lock = threading.Lock()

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

    def _default_cache(self) -> Path:
        from lindoma.user_paths import current

        cache = current().kokoro_cache_dir
        cache.mkdir(parents=True, exist_ok=True)
        return cache

    def _model_path(self) -> Path:
        return file_path(self._cache_dir, KOKORO_MODEL)

    def _voices_path(self) -> Path:
        return file_path(self._cache_dir, KOKORO_STYLES)

    def _is_model_downloaded(self) -> bool:
        return all_match(self._cache_dir, (KOKORO_STYLES, KOKORO_MODEL), looks_installed)

    def is_ready(self) -> bool:
        return self._is_model_downloaded()

    def ensure_model(
        self,
        *,
        on_progress: ProgressCallback | None = None,
        check_cancelled: Callable[[], None] | None = None,
    ) -> tuple[Path, Path]:
        """Download the missing files of the shared package."""
        install_files(
            self._cache_dir,
            (KOKORO_MODEL, KOKORO_STYLES),
            KOKORO_ORIGINS,
            on_progress,
            check_cancelled,
        )
        return self._model_path(), self._voices_path()

    def ensure_voice(self, voice_id: str | None = None) -> None:
        """Ensure the shared assets, rejecting unknown voice IDs before a fetch."""
        own = self._own_voice(voice_id) if voice_id is not None else None
        if (own is None or uses_package(own)) and not self.is_ready():
            raise KokoroModelNotReady(_NOT_READY)

    @staticmethod
    def _own_voice(voice_id: str) -> CommunityVoice | None:
        """Return an own voice with intact files, None for a voice of the package."""
        if voice_id in KOKORO_VOICE_IDS:
            return None
        voice = voice_downloader.own_voice(voice_id)
        if voice is None or not voice.kokoro_language:
            raise ValueError(f"Unknown Kokoro voice: {voice_id!r}")
        if not has_files(voice, voice_downloader.PIPER_CACHE_DIR, matches_digest):
            raise KokoroModelNotReady(_DAMAGED)
        return voice

    def _load(self, own: CommunityVoice | None) -> Kokoro:
        """Keep one model in memory; the model of another voice replaces it."""
        if own is None or uses_package(own):
            key, model, styles = KOKORO_MODEL.sha256, self._model_path(), self._voices_path()
        else:
            directory = voice_downloader.PIPER_CACHE_DIR
            key = own.model_sha256
            model = kokoro_model_path(key, directory)
            styles = style_path(own.id, directory)
        with self._load_lock:
            if self._loaded is None or self._loaded[0] != key:
                if key == KOKORO_MODEL.sha256 and not all_match(
                    self._cache_dir, (KOKORO_STYLES, KOKORO_MODEL), matches_digest
                ):
                    raise KokoroModelNotReady(_NOT_READY)
                from kokoro_onnx import Kokoro

                self._loaded = None
                self._loaded = (key, Kokoro(str(model), str(styles)))
            return self._loaded[1]

    def list_voices(self) -> list[Voice]:
        """List the voices of the package and the own ones, flagged with model presence."""
        is_local = self._is_model_downloaded()
        own = installed_voices(voice_downloader.PIPER_CACHE_DIR, with_package=is_local)
        return [
            *(_build_kokoro_voice(vid, is_local) for vid in KOKORO_VOICE_IDS),
            *(_build_own_voice(voice) for voice in own),
        ]

    def _synthesize_wav(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Run local Kokoro inference and wrap the PCM output in a WAV container."""
        if speed <= 0:
            raise ValueError(f"speed must be positive, got {speed}")
        speed = max(MIN_SPEED, min(MAX_SPEED, speed))
        own = self._own_voice(voice_id)
        if own is None:
            voice, lang = voice_id, kokoro_lang(voice_id)
        else:
            voice = np.load(style_path(voice_id, voice_downloader.PIPER_CACHE_DIR))
            lang = own.kokoro_language

        audio, sr = self._load(own).create(text, voice=voice, speed=speed, lang=lang)
        return pcm_wav(to_pcm(audio), sr)

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech and return WAV bytes (16-bit PCM, 24 kHz mono)."""
        return self._synthesize_wav(text, voice_id, speed)
