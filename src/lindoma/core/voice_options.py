"""Voices offered by the simple mode and the engine that speaks each of them."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from lindoma.core import own_kokoro, voice_downloader
from lindoma.core.community_voices import custom_name
from lindoma.core.voice_downloader import installed_piper_voices, is_voice_installed, own_voice
from lindoma.voices.engines import ENGINES, engine_by_prefix
from lindoma.voices.index import load_voice_index

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping

    from lindoma.voices.index import VoiceMetadata
    from lindoma.voices.model import Voice

DEFAULT_VOICE = "ru_RU-irina-medium"


@dataclass(frozen=True)
class VoiceOption:
    """A voice offered by the simple-mode GUI."""

    id: str
    label: str
    engine: str
    is_default: bool = False


CURATED_VOICES: tuple[VoiceOption, ...] = (
    VoiceOption(DEFAULT_VOICE, "Ирина (Piper, RU, локально)", "piper", is_default=True),
    VoiceOption("ru_RU-denis-medium", "Денис (Piper, RU, локально)", "piper"),
    VoiceOption("en_US-lessac-medium", "Lessac (Piper, EN, локально)", "piper"),
    VoiceOption("ru-RU-SvetlanaNeural", "Светлана (Edge, RU, облако)", "edge"),
    VoiceOption("ru-RU-DmitryNeural", "Дмитрий (Edge, RU, облако)", "edge"),
    VoiceOption("en-US-AriaNeural", "Aria (Edge, EN, облако)", "edge"),
    VoiceOption("en-US-GuyNeural", "Guy (Edge, EN, облако)", "edge"),
    VoiceOption("af_heart", "Heart (Kokoro, EN, локально)", "kokoro"),
    VoiceOption("am_michael", "Michael (Kokoro, EN, локально)", "kokoro"),
    VoiceOption("jf_alpha", "Alpha (Kokoro, JA, локально)", "kokoro"),
)
_CURATED_ENGINES = {option.id: option.engine for option in CURATED_VOICES}


@lru_cache(maxsize=1)
def _index() -> dict[str, VoiceMetadata]:
    """Read the bundled index once; the app works without it."""
    try:
        return {entry.voice_id: entry for entry in load_voice_index()}
    except (OSError, ValueError):
        return {}


def _index_ids(engine: str) -> set[str]:
    return {voice_id for voice_id, entry in _index().items() if entry.engine == engine}


def resolve_engine_name(voice_id: str) -> str:
    """Map a voice id to its engine; unknown voices default to Piper."""
    spec = engine_by_prefix(voice_id)
    return spec.name if spec else _CURATED_ENGINES.get(voice_id, "piper")


def find_engine_name(voice_id: str, live_edge_ids: Collection[str] = ()) -> str:
    """Map a voice id to its engine, preferring an installed Piper model over the index.

    ``live_edge_ids`` are Edge voices newer than the bundled index.
    """
    if engine_by_prefix(voice_id) or voice_id in _CURATED_ENGINES:
        return resolve_engine_name(voice_id)
    own = own_voice(voice_id)
    if own or is_voice_installed(voice_id):
        return own.engine if own else "piper"
    if voice_id in live_edge_ids:
        return "edge"
    entry = _index().get(voice_id)
    if entry is not None:
        return entry.engine
    owners = (spec.name for spec in ENGINES.values() if voice_id in spec.voice_ids())
    return next(owners, "piper")


def _display_name(voice_id: str, engine: str) -> str:
    """Human-readable voice name from a voice id."""
    spec = ENGINES[engine]
    if spec.id_prefix:
        return voice_id.rpartition("_")[2].title()
    name = voice_id
    if engine == "edge":
        name = voice_id.rsplit("-", 1)[-1].removesuffix("Neural")
    elif custom := custom_name(voice_id):
        return custom
    elif "-" in voice_id:
        name = voice_id.split("-")[1]
    return name.replace("_", " ").strip() or voice_id


def _option(voice_id: str, engine: str, language: str) -> VoiceOption:
    spec = ENGINES[engine]
    place = "облако" if spec.cloud else "локально"
    details = ", ".join(part for part in (spec.title, language, place) if part)
    return VoiceOption(voice_id, f"{_display_name(voice_id, engine)} ({details})", engine)


def list_voice_options(
    live_edge: Mapping[str, Voice], is_ready: Callable[[str], bool]
) -> list[VoiceOption]:
    """List Edge voices and the installed local ones without a network request."""
    has_kokoro = is_ready("kokoro")
    own = own_kokoro.installed_voices(voice_downloader.PIPER_CACHE_DIR, with_package=has_kokoro)
    found: list[tuple[str, Iterable[str]]] = [
        ("edge", sorted(_index_ids("edge") | live_edge.keys())),
        ("piper", installed_piper_voices()),
        ("silero", ENGINES["silero"].voice_ids() if is_ready("silero") else ()),
        ("silero_cis", ENGINES["silero_cis"].voice_ids() if is_ready("silero_cis") else ()),
        ("kokoro_ru", ENGINES["kokoro_ru"].voice_ids() if is_ready("kokoro_ru") else ()),
        ("kokoro", sorted(_index_ids("kokoro")) if has_kokoro else ()),
        ("kokoro", (voice.id for voice in own)),
    ]
    options: dict[str, VoiceOption] = {}
    for engine, voice_ids in found:
        for voice_id in voice_ids:
            if voice_id in options:
                continue
            entry = live_edge.get(voice_id) or _index().get(voice_id)
            options[voice_id] = _option(voice_id, engine, entry.language if entry else "")
    return list(options.values())
