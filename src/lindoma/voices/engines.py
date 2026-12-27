"""What the app knows about each speech engine without loading it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from pathlib import Path

    from lindoma.tts._base_types import BaseEngine
    from lindoma.user_paths import UserDataPaths


def _create_edge(cache_dir: Path | None) -> BaseEngine:
    from lindoma.tts.edge_engine import EdgeTTSEngine

    return EdgeTTSEngine(cache_dir)


def _create_piper(cache_dir: Path | None) -> BaseEngine:
    from lindoma.tts.piper_engine import PiperEngine

    return PiperEngine(cache_dir)


def _create_kokoro(cache_dir: Path | None) -> BaseEngine:
    from lindoma.tts.kokoro_engine import KokoroEngine

    return KokoroEngine(cache_dir)


def _create_kokoro_ru(cache_dir: Path | None) -> BaseEngine:
    from lindoma.tts.kokoro_ru import KokoroRuEngine

    return KokoroRuEngine(cache_dir)


def _create_silero(cache_dir: Path | None) -> BaseEngine:
    from lindoma.tts.silero_engine import SileroEngine

    return SileroEngine(cache_dir)


def _create_silero_cis(cache_dir: Path | None) -> BaseEngine:
    from lindoma.tts.silero_cis import SileroCisEngine

    return SileroCisEngine(cache_dir)


def _kokoro_voices() -> Collection[str]:
    from lindoma.tts.kokoro_engine import KOKORO_VOICE_IDS

    return KOKORO_VOICE_IDS


def _kokoro_ru_voices() -> Collection[str]:
    from lindoma.core.voice_pins import KOKORO_RU_STYLES

    return KOKORO_RU_STYLES


def _silero_voices() -> Collection[str]:
    from lindoma.tts.silero_engine import SILERO_VOICE_IDS

    return SILERO_VOICE_IDS


def _silero_cis_voices() -> Collection[str]:
    from lindoma.tts.silero_cis import SILERO_CIS_VOICE_IDS

    return SILERO_CIS_VOICE_IDS


@dataclass(frozen=True)
class EngineSpec:
    """One engine family. ``create(None)`` uses the cache of the active profile."""

    name: str  # equals the VoiceSource value
    title: str
    color: str
    create: Callable[[Path | None], BaseEngine]
    cache_dir: Callable[[UserDataPaths], Path]
    cloud: bool = False
    # speak() takes cancel_event; the engine must be cancelled on Stop and closed after use.
    own_process: bool = False
    # speak() needs the text of speech_text.checked_silero_text().
    silero_text: bool = False
    # Voices come in packages that must be installed before a session starts.
    packaged: bool = False
    # An ID with this prefix belongs to this engine or to none.
    id_prefix: str = ""
    # The fixed voices of the engine; empty when they come from the index or the disk.
    voice_ids: Callable[[], Collection[str]] = tuple


# The order of the catalog and of the API.
ENGINES: dict[str, EngineSpec] = {
    spec.name: spec
    for spec in (
        EngineSpec(
            name="edge",
            title="Edge",
            color="#0078d4",
            create=_create_edge,
            cache_dir=lambda paths: paths.edge_cache_dir,
            cloud=True,
        ),
        EngineSpec(
            name="piper",
            title="Piper",
            color="#2ecc71",
            create=_create_piper,
            cache_dir=lambda paths: paths.piper_cache_dir,
        ),
        EngineSpec(
            name="kokoro",
            title="Kokoro",
            color="#e74c3c",
            create=_create_kokoro,
            cache_dir=lambda paths: paths.kokoro_cache_dir,
            packaged=True,
            voice_ids=_kokoro_voices,
        ),
        EngineSpec(
            name="kokoro_ru",
            title="Kokoro RU",
            color="#e67e22",
            create=_create_kokoro_ru,
            cache_dir=lambda paths: paths.cache_dir / "kokoro_ru",
            packaged=True,
            id_prefix="kokoro_ru_",
            voice_ids=_kokoro_ru_voices,
        ),
        EngineSpec(
            name="silero",
            title="Silero",
            color="#4c6cb9",
            create=_create_silero,
            cache_dir=lambda paths: paths.cache_dir / "silero",
            own_process=True,
            silero_text=True,
            packaged=True,
            id_prefix="silero_ru_",
            voice_ids=_silero_voices,
        ),
        EngineSpec(
            name="silero_cis",
            title="Silero CIS",
            color="#2f8f9d",
            create=_create_silero_cis,
            cache_dir=lambda paths: paths.cache_dir / "silero",
            own_process=True,
            silero_text=True,
            packaged=True,
            id_prefix="silero_cis_",
            voice_ids=_silero_cis_voices,
        ),
    )
}


def engine_by_prefix(voice_id: str) -> EngineSpec | None:
    """Find the engine that reserved the prefix of the ID; an unknown voice is an error."""
    for spec in ENGINES.values():
        if spec.id_prefix and voice_id.startswith(spec.id_prefix):
            if voice_id not in spec.voice_ids():
                message = f"Неизвестный голос {spec.title}: {voice_id}"
                raise ValueError(message)
            return spec
    return None
