"""Kokoro TTS engine adapter — EXPERIMENTAL, not fully implemented.

This engine does NOT do in-process inference: it shells out to an external
``kokoro`` CLI binary via ``subprocess`` and requires the Kokoro-82M ONNX model
plus voices bin to be downloaded into the cache dir first. It lists 15 voices.

Because synthesis is not proven in-repo, kokoro is excluded from the voice
catalog and simple mode (see ``lindoma.voices.registry._EXPERIMENTAL_SOURCES``).
It remains in ``VoiceRegistry.engines`` only so hardware recommendations can
still account for it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from lindoma.tts._base_types import BaseEngine
from lindoma.voices.model import (
    Voice, VoiceSource, VoiceQuality, VoiceGender, VoicePreview,
)


# Kokoro-82M voice metadata
# Source: hexgrad/Kokoro-82M on HuggingFace
KOKORO_VOICES = [
    # English voices
    ("af", "American Female (default)", "en", "English", VoiceQuality.HIGH, VoiceGender.FEMALE, "us", 380),
    ("am", "American Male", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "us", 380),
    ("bm", "British Male", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "gb", 380),
    ("bf", "British Female", "en", "English", VoiceQuality.HIGH, VoiceGender.FEMALE, "gb", 380),
    ("aw", "Australian Female", "en", "English", VoiceQuality.HIGH, VoiceGender.FEMALE, "au", 380),
    ("bw", "Australian Male", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "au", 380),
    ("if", "Indian Female", "en", "English", VoiceQuality.HIGH, VoiceGender.FEMALE, "in", 380),
    ("im", "Indian Male", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "in", 380),
    ("nm", "New Zealand Male", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "nz", 380),
    ("nf", "New Zealand Female", "en", "English", VoiceQuality.HIGH, VoiceGender.FEMALE, "nz", 380),
    ("scottish_male", "Scottish Male", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "gb-scottish", 380),

    # Other language voices (some supported)
    ("ja_male", "Japanese Male", "ja", "日本語", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 380),
    ("ja_female", "Japanese Female", "ja", "日本語", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 380),
    ("zh_male", "Chinese Male", "zh", "中文", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 380),
    ("zh_female", "Chinese Female", "zh", "中文", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 380),
]


class KokoroEngine(BaseEngine):
    """Adapter for Kokoro-82M TTS — EXPERIMENTAL, not fully implemented.

    Delegates synthesis to an external ``kokoro`` CLI via ``subprocess``; there
    is no in-process ONNX inference here. Requires ``kokoro-v1.0.onnx`` and
    ``voices-v1.0.bin`` in the cache dir and the ``kokoro`` binary on PATH.
    """

    #: Marks this engine as experimental / not proven in-repo. It is filtered
    #: out of the voice catalog and simple mode by the registry.
    experimental = True

    def __init__(self, cache_dir: Path | str | None = None):
        self._cache_dir = Path(cache_dir) if cache_dir else self._default_cache()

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
        cache = Path.home() / ".cache" / "lindoma" / "kokoro"
        cache.mkdir(parents=True, exist_ok=True)
        return cache

    def list_voices(self) -> list[Voice]:
        voices = []
        for (vid, name, lang, lang_name, quality, gender, accent, size) in KOKORO_VOICES:
            is_local = self._is_model_downloaded(vid)
            voices.append(Voice(
                id=vid,
                name=name,
                source=VoiceSource.KOKORO,
                language=lang,
                language_name=lang_name,
                quality=quality,
                gender=gender,
                accent=accent,
                is_local=is_local,
                download_size_mb=size if not is_local else 0,
                tags=[quality.value, gender.value, "neural"],
            ))
        return voices

    def _is_model_downloaded(self, voice_id: str) -> bool:
        """Check if Kokoro model + voices.bin exist."""
        model_path = self._cache_dir / "kokoro-v1.0.onnx"
        voices_path = self._cache_dir / "voices-v1.0.bin"
        return model_path.exists() and voices_path.exists()

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech using Kokoro."""
        import subprocess
        import tempfile

        model_path = self._cache_dir / "kokoro-v1.0.onnx"
        voices_path = self._cache_dir / "voices-v1.0.bin"
        if not model_path.exists():
            raise FileNotFoundError(
                f"Kokoro model not found. Download from: "
                f"https://huggingface.co/hexgrad/Kokoro-82M"
            )

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            output_file = Path(tmp.name)

        cmd = [
            "kokoro",
            "--model", str(model_path),
            "--voices", str(voices_path),
            "--voice", voice_id,
            "--output", str(output_file),
            "--text", text,
        ]
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError(f"Kokoro error: {result.stderr.decode()}")

        audio = output_file.read_bytes()
        output_file.unlink(missing_ok=True)
        return audio

    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path:
        """Generate speech to file."""
        model_path = self._cache_dir / "kokoro-v1.0.onnx"
        voices_path = self._cache_dir / "voices-v1.0.bin"
        subprocess.run(
            ["kokoro", "--model", str(model_path), "--voices", str(voices_path),
             "--voice", voice_id, "--output", str(output_path), "--text", text],
            capture_output=True, timeout=30,
        )
        return output_path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        audio = self.speak(sample_text[:30], voice_id)
        return VoicePreview(
            voice_id=voice_id,
            audio_data=audio,
            duration_ms=len(audio) * 1000 // 32000,
            engine="kokoro",
        )
