"""Silero voices for the languages of the CIS, one model for all of them."""

from __future__ import annotations

from typing import NamedTuple

from lindoma.tts.silero_engine import SileroEngine
from lindoma.voices.model import Voice, VoiceGender, VoiceQuality, VoiceSource

_PREFIX = "silero_cis_"


class _Language(NamedTuple):
    code: str  # ISO 639, as in the catalog
    name: str
    speakers: tuple[str, ...]


# By the prefix of the speakers in the model.
_LANGUAGES = {
    "aze": _Language("az", "Азербайджанский", ("gamat",)),
    "bak": _Language("ba", "Башкирский", ("aigul", "alfia", "alfia2", "miyau", "ramilia")),
    "bel": _Language("be", "Белорусский", ("anatoliy", "dmitriy", "larisa")),
    "chv": _Language("cv", "Чувашский", ("ekaterina",)),
    "erz": _Language("myv", "Эрзянский", ("alexandr",)),
    "hye": _Language("hy", "Армянский", ("zara",)),
    "kat": _Language("ka", "Грузинский", ("vika",)),
    "kaz": _Language("kk", "Казахский", ("zhadyra", "zhazira")),
    "kbd": _Language("kbd", "Кабардино-черкесский", ("eduard",)),
    "kir": _Language("ky", "Киргизский", ("nurgul",)),
    "kjh": _Language("kjh", "Хакасский", ("karina", "sibday")),
    "mdf": _Language("mdf", "Мокшанский", ("oksana",)),
    "sah": _Language("sah", "Якутский", ("zinaida",)),
    "tat": _Language("tt", "Татарский", ("albina", "marat")),
    "tgk": _Language("tg", "Таджикский", ("onaoy", "safarhuja")),
    "udm": _Language("udm", "Удмуртский", ("bogdan",)),
    "ukr": _Language("uk", "Украинский", ("igor", "roman")),
    "uzb": _Language("uz", "Узбекский", ("saida",)),
    "xal": _Language("xal", "Калмыцкий", ("kejilgan", "kermen")),
}
# The model speaks Russian with every voice except these two.
_NO_RUSSIAN = {"anatoliy", "larisa"}
_MALE = {
    "alexandr",
    "anatoliy",
    "bogdan",
    "dmitriy",
    "eduard",
    "igor",
    "kejilgan",
    "marat",
    "miyau",
    "roman",
    "safarhuja",
}
# The publisher does not say, and the pitch is between the two.
_UNKNOWN = {"gamat", "sibday"}


def _gender(speaker: str) -> VoiceGender:
    if speaker in _UNKNOWN:
        return VoiceGender.NEUTRAL
    return VoiceGender.MALE if speaker in _MALE else VoiceGender.FEMALE


def _voice(prefix: str, language: _Language, speaker: str) -> Voice:
    return Voice(
        id=f"{_PREFIX}{prefix}_{speaker}",
        name=speaker.title(),
        source=VoiceSource.SILERO_CIS,
        language=language.code,
        language_name=language.name,
        quality=VoiceQuality.HIGH,
        gender=_gender(speaker),
        tags=("neural", "offline", "MIT"),
    )


def _voices() -> tuple[Voice, ...]:
    speakers = {name for language in _LANGUAGES.values() for name in language.speakers}
    russian = _Language("ru", "Русский", tuple(sorted(speakers - _NO_RUSSIAN)))
    return tuple(
        _voice(prefix, language, speaker)
        for prefix, language in {**_LANGUAGES, "ru": russian}.items()
        for speaker in language.speakers
    )


SILERO_CIS_VOICES = _voices()
SILERO_CIS_VOICE_IDS = tuple(voice.id for voice in SILERO_CIS_VOICES)


class SileroCisEngine(SileroEngine):
    """The process of SileroEngine with another model; both use one runtime."""

    id = "silero_cis"
    name = "Silero CIS (local)"
    ram_impact_mb = 800
    voices = SILERO_CIS_VOICES
    id_prefix = _PREFIX
    package_name = "cis"
