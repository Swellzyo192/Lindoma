"""
edge-tts engine adapter — Microsoft Edge TTS voices.

Cloud engine for weak hardware: 300+ real voices from
``edge_tts.list_voices()``, mapped to the unified :class:`Voice` model
and cached (memory -> disk -> network). ``Communicate`` streams MP3;
it is decoded to 16-bit PCM WAV via soundfile so the same volume/play
path works as for local engines.
"""

from __future__ import annotations

import asyncio
import io
import json
import threading
import wave
from pathlib import Path
from typing import Optional

from lindoma.tts._base_types import BaseEngine
from lindoma.user_paths import UserDataPaths
from lindoma.voices.model import (
    Voice, VoiceSource, VoiceQuality, VoiceGender, VoicePreview,
)


# Disk cache for the real Edge TTS voice catalog (offline-friendly).
# LAZY: the directory comes from the active UserDataPaths (current()), not
# fixed at import-time — module import creates no directories and does not
# bind the path to a profile before apply_user_paths.
def _edge_cache_dir() -> Path:
    from lindoma.user_paths import current
    return current().edge_cache_dir


def _edge_voices_cache() -> Path:
    return _edge_cache_dir() / "edge_voices.json"


class EdgeTTSEngine(BaseEngine):
    """Adapter for Microsoft Edge TTS (cloud, 300+ real voices)."""

    def __init__(self, cache_dir: Path | str | None = None) -> None:
        self._voice_cache: list[Voice] | None = None
        self._voice_cache_lock = threading.Lock()
        # Portable override; None means "use the module-level profile default".
        self._cache_dir = Path(cache_dir) if cache_dir else None

    def _cache_root(self) -> Path:
        """Cache root: the injected dir, else the module-level profile default."""
        return self._cache_dir if self._cache_dir is not None else _edge_cache_dir()

    def _voices_cache_file(self) -> Path:
        """edge_voices.json path: under the injected dir, else the module default."""
        if self._cache_dir is not None:
            return self._cache_dir / "edge_voices.json"
        return _edge_voices_cache()

    @property
    def id(self) -> str:
        return "edge"

    @property
    def name(self) -> str:
        return "edge-tts"

    @property
    def is_cloud(self) -> bool:
        return True

    @property
    def cpu_impact(self) -> str:
        return "none"

    @property
    def ram_impact_mb(self) -> int:
        return 10

    def cached_voices(self) -> list[Voice] | None:
        """Return the memory/disk snapshot; never contact the network."""
        with self._voice_cache_lock:
            if self._voice_cache is None:
                self._voice_cache = self._load_disk_cache()
            voices = self._voice_cache
            return list(voices) if voices else None

    def list_voices(self) -> list[Voice]:
        """Get the live Edge catalog, reusing a snapshot when available."""
        return self.cached_voices() or self.refresh_voices()

    def refresh_voices(self) -> list[Voice]:
        """Refresh from Edge; keep the last good cache on failure or empty output."""
        voices = [v for v in (self._map_voice(item) for item in self._fetch_raw_voices()) if v]
        if voices:
            with self._voice_cache_lock:
                self._voice_cache = voices
            self._save_disk_cache(voices)
        return list(voices)

    def _fetch_raw_voices(self) -> list[dict[str, object]]:
        """Bound the request; this synchronous API belongs off the GUI thread."""
        from lindoma.core.privacy import require_network
        require_network()
        import edge_tts

        async def fetch() -> list[dict[str, object]]:
            return await asyncio.wait_for(edge_tts.list_voices(), timeout=8.0)

        return asyncio.run(fetch())

    @staticmethod
    def _map_voice(item: dict[str, object]) -> Optional[Voice]:
        """Map one ``edge_tts.list_voices()`` dict entry to a unified Voice."""
        short_name = str(item.get("ShortName") or "").strip()
        if not short_name:
            return None
        locale = str(item.get("Locale") or short_name)
        lang = locale.split("-")[0].lower()
        try:
            gender: Optional[VoiceGender] = VoiceGender.from_string(str(item.get("Gender") or ""))
        except ValueError:
            gender = None
        name = str(item.get("FriendlyName") or "").strip() or EdgeTTSEngine._format_name(short_name)
        return Voice(
            id=short_name,
            name=name,
            source=VoiceSource.EDGE,
            language=lang,
            language_name=EdgeTTSEngine._get_language_name(lang),
            quality=VoiceQuality.NEURAL,
            gender=gender,
            accent=EdgeTTSEngine._extract_accent(short_name),
            is_local=False,
            tags=tuple(EdgeTTSEngine._guess_tags(short_name, lang)),
        )

    def _load_disk_cache(self) -> Optional[list[Voice]]:
        """Load previously cached voices; None when absent or unreadable."""
        try:
            data = json.loads(self._voices_cache_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        entries = data.get("voices") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return None
        voices: list[Voice] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                gender = VoiceGender.from_string(entry["gender"]) if entry.get("gender") else None
                voices.append(Voice(
                    id=str(entry["id"]),
                    name=str(entry["name"]),
                    source=VoiceSource.EDGE,
                    language=str(entry["language"]),
                    language_name=str(entry.get("language_name") or ""),
                    quality=VoiceQuality.NEURAL,
                    gender=gender,
                    accent=entry.get("accent"),
                    is_local=False,
                    tags=tuple(entry.get("tags") or ()),
                ))
            except (KeyError, TypeError, ValueError):
                continue
        return voices or None

    def _save_disk_cache(self, voices: list[Voice]) -> None:
        """Best-effort disk cache write (never raises)."""
        try:
            self._cache_root().mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "voices": [
                    {
                        "id": v.id,
                        "name": v.name,
                        "language": v.language,
                        "language_name": v.language_name,
                        "gender": v.gender.value if v.gender else None,
                        "accent": v.accent,
                        "tags": list(v.tags),
                    }
                    for v in voices
                ],
            }
            self._voices_cache_file().write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except (OSError, TypeError, ValueError):
            pass

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech via edge-tts and return 16-bit PCM WAV bytes.

        ``edge_tts.Communicate`` streams MP3; it is decoded with soundfile
        (libsndfile) so downstream volume/play code sees plain PCM WAV.
        """
        from lindoma.core.privacy import require_network
        require_network()
        text = text.strip()
        if not text:
            raise ValueError("No text to synthesize")
        rate = self._format_rate(speed)
        from aiohttp import ClientError
        from edge_tts.exceptions import EdgeTTSException

        try:
            mp3_bytes = asyncio.run(self._stream_mp3(text, voice_id, rate))
        except (ClientError, EdgeTTSException):
            # Maintain the runtime's network fallback contract without leaking
            # vendor exception details or importing cloud libraries at startup.
            raise ConnectionError("Edge TTS service request failed") from None
        return self._mp3_to_wav(mp3_bytes)

    @staticmethod
    def _format_rate(speed: float) -> str:
        """edge-tts rate string: 1.0 -> '+0%', 0.5 -> '-50%', 1.25 -> '+25%'."""
        # The UI specifies rates to a whole percent. Truncation turns e.g.
        # 0.9 into -9% because the binary float is just above -10.
        return f"{round((speed - 1.0) * 100):+d}%"

    @staticmethod
    async def _stream_mp3(text: str, voice_id: str, rate: str) -> bytes:
        """Stream the MP3 body for one utterance from the Edge endpoint."""
        import edge_tts

        communicate = edge_tts.Communicate(text, voice_id, rate=rate)
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        mp3 = b"".join(chunks)
        if not mp3:
            raise RuntimeError("Edge TTS returned no audio data")
        return mp3

    @staticmethod
    def _mp3_to_wav(mp3_bytes: bytes) -> bytes:
        """Decode MP3 to 16-bit PCM WAV via soundfile (libsndfile >= 1.1)."""
        import soundfile

        try:
            data, sample_rate = soundfile.read(io.BytesIO(mp3_bytes))
        except Exception as exc:  # noqa: BLE001 — libsndfile raises various types
            raise RuntimeError(f"Failed to decode Edge TTS MP3: {exc}") from exc
        buf = io.BytesIO()
        soundfile.write(buf, data, sample_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path:
        """Generate speech to a WAV file (decoded MP3, same bytes as speak())."""
        wav_bytes = self.speak(text, voice_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(wav_bytes)
        return output_path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a preview clip; duration comes from the decoded WAV header."""
        audio = self.speak(sample_text[:50], voice_id, speed=1.0)
        return VoicePreview(
            voice_id=voice_id,
            audio_data=audio,
            duration_ms=self._wav_duration_ms(audio),
            engine="edge",
        )

    @staticmethod
    def _wav_duration_ms(wav_bytes: bytes) -> int:
        """Exact duration in milliseconds from a PCM WAV header (0 if invalid)."""
        try:
            with wave.open(io.BytesIO(wav_bytes)) as wav:
                frames = wav.getnframes()
                rate = wav.getframerate()
        except (EOFError, wave.Error):
            return 0
        return int(frames * 1000 / rate) if rate else 0

    # --- Helpers ---

    @staticmethod
    def _format_name(voice_id: str) -> str:
        """Parse 'en-US-AvaMultilingualNeural' → 'Ava (English US)'."""
        parts = voice_id.split("-")
        if len(parts) < 3:
            return voice_id
        return f"{parts[2]} ({parts[0]}-{parts[1]})"

    @staticmethod
    def _extract_accent(voice_id: str) -> Optional[str]:
        parts = voice_id.split("-")
        if len(parts) >= 2:
            return parts[1].lower()
        return None

    @staticmethod
    def _get_language_name(lang: str) -> str:
        names = {
            "en": "English", "ru": "Русский", "de": "Deutsch", "fr": "Français",
            "es": "Español", "ja": "日本語", "zh": "中文", "ko": "한국어",
            "pt": "Português", "it": "Italiano", "nl": "Nederlands", "pl": "Polski",
            "ar": "العربية", "tr": "Türkçe",
        }
        return names.get(lang, lang)

    @staticmethod
    def _guess_tags(voice_id: str, lang: str) -> list[str]:
        tags: list[str] = []
        if "multilingual" in voice_id.lower():
            tags.append("multilingual")
        if lang == "en" and "gb" in voice_id.lower():
            tags.append("british")
        if lang == "en" and "us" in voice_id.lower():
            tags.append("american")
        return tags
