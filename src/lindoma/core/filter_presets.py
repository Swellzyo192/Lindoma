"""Optional Russian and English word sets for the speech filter.

Our own lists, not the ban lists of Twitch or YouTube. Only whole words match, so
every form is listed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from lindoma.core.settings_store import update_settings

if TYPE_CHECKING:
    from pathlib import Path

_PROFANITY = (
    "блядь",
    "бляди",
    "блядство",
    "блять",
    "ёбаный",
    "ёбаная",
    "ёбаное",
    "ёбаные",
    "ебать",
    "ебануться",
    "ебанулся",
    "ебанулись",
    "ебучий",
    "ебучая",
    "заебал",
    "заебала",
    "заебали",
    "заебись",
    "наебать",
    "наебал",
    "наебали",
    "нахуя",
    "нахуй",
    "пизда",
    "пиздец",
    "пиздеть",
    "пиздёж",
    "пиздят",
    "хуй",
    "хуйня",
    "хуйню",
    "хуёвый",
    "хуёвая",
    "fuck",
    "fucks",
    "fucked",
    "fucker",
    "fuckers",
    "fucking",
    "motherfucker",
    "motherfuckers",
    "motherfucking",
    "bullshit",
    "shit",
    "shits",
    "shitty",
    "horseshit",
    "holy shit",
    "what the fuck",
)
_INSULTS = (
    "мудак",
    "мудаки",
    "мудаком",
    "мудила",
    "мразь",
    "мразина",
    "ублюдок",
    "ублюдки",
    "ублюдком",
    "уёбок",
    "уёбки",
    "долбоёб",
    "долбоёбы",
    "ты ничтожество",
    "ты позорище",
    "тупая мразь",
    "тупой мудак",
    "asshole",
    "assholes",
    "dickhead",
    "dickheads",
    "shithead",
    "shitheads",
    "dumbass",
    "dumbasses",
    "piece of shit",
    "you are worthless",
    "go fuck yourself",
)


@dataclass(frozen=True)
class FilterPreset:
    id: str
    platform: str
    label_ru: str
    label_en: str
    terms: tuple[str, ...]


PRESETS = (
    FilterPreset("twitch_profanity", "twitch", "Мат", "Profanity", _PROFANITY),
    FilterPreset("twitch_insults", "twitch", "Грубые оскорбления", "Abusive insults", _INSULTS),
    FilterPreset("youtube_profanity", "youtube", "Мат", "Profanity", _PROFANITY),
    FilterPreset("youtube_insults", "youtube", "Грубые оскорбления", "Abusive insults", _INSULTS),
)
PRESET_IDS = tuple(preset.id for preset in PRESETS)


def save_first_start_choice(path: Path, *, block: bool) -> None:
    def write(data: dict[str, object]) -> None:
        # Another instance can create the profile while the question is open.
        if os.path.lexists(path):
            raise FileExistsError(path)
        data["filters"] = {"preset_ids": ["twitch_profanity", "youtube_profanity"] if block else []}

    update_settings(path, write)


def allow_stress(pattern: str) -> str:
    """Accept a stressed vowel in the Silero notation: "прив+ет"."""
    return re.sub("([аеёиоуыэюя])", r"\\+?\1", pattern, flags=re.IGNORECASE)


def _term_pattern(term: str) -> str:
    any_yo = re.sub("[её]", "[её]", allow_stress(term))
    return any_yo.replace(" ", r"\s+")


@lru_cache(maxsize=32)
def preset_pattern(preset_ids: tuple[str, ...], platform: str | None) -> re.Pattern[str] | None:
    """Match the words of the chosen presets of ``platform``; None when there are none."""
    terms = [
        term
        for preset in PRESETS
        if preset.id in preset_ids and preset.platform == platform
        for term in preset.terms
    ]
    if not terms:
        return None
    longest_first = sorted(terms, key=len, reverse=True)
    words = "|".join(_term_pattern(term) for term in longest_first)
    return re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)
