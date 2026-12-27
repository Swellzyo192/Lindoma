"""Opt-in author names for speech, never a second queue item."""
from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Literal, TypeAlias, TYPE_CHECKING

from lindoma.core.settings_store import SettingsData, read_settings, update_settings
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.user_paths import current

if TYPE_CHECKING:
    from lindoma.core.message_filters import MessageFilter

AuthorMode: TypeAlias = Literal["never", "always", "change"]
AuthorKey: TypeAlias = tuple[str, str]
MAX_NAME = 48


def load(path: Path | None = None) -> AuthorMode:
    value = read_settings(path or current().settings_file).get("author_speech")
    if value == "always":
        return "always"
    if value == "change":
        return "change"
    return "never"


def save(mode: str, path: Path | None = None) -> None:
    if mode not in ("never", "always", "change"):
        raise ValueError("Invalid author announcement mode")
    def merge(data: SettingsData) -> None:
        data["author_speech"] = mode
    update_settings(path or current().settings_file, merge)


def identity(platform: str, name: object) -> AuthorKey | None:
    if not isinstance(name, str) or not 0 < len(name) <= MAX_NAME:
        return None
    if not any(c.isalpha() for c in name) or not all(
            c.isalpha() or c.isdecimal() or c in " _-" for c in name):
        return None
    return platform, unicodedata.normalize("NFC", name).casefold().strip()


def compose(body: str, name: str, voice: str, checker: MessageFilter, *,
            platform: str, limit: int, silero: bool) -> str | None:
    """Omit the optional name if it would alter, invalidate or expose the body."""
    from lindoma.core.message_filters import FilteredSynthesis
    if identity(platform, name) is None:
        return None
    if len(body) + len(name) + 2 > limit:
        return None
    approved = checker.check_content(name, platform=platform)
    if approved.action != "keep" or approved.text != name:
        return None
    name = unicodedata.normalize("NFC", name).strip().replace("_", " ")
    if silero:
        from lindoma.tts import mixed_ru_en
        from lindoma.tts.silero_engine import SileroTextError
        try:
            if voice in mixed_ru_en.VOICES and any(c.isascii() and c.isalpha() for c in name):
                adapted = mixed_ru_en.adapt(name, voice, mixed_ru_en.load_lexicon(), enabled=True)
                if "неизвестное слово" in adapted.text:
                    return None
                name = adapted.text
            if voice in mixed_ru_en.VOICES and any(
                    ch.isalpha() and ch.lower() not in "абвгдеёжзийклмнопрстуфхцчшщъыьэюя" for ch in name):
                return None
            approved = checker.check_content(name, platform=platform)
            if approved.action != "keep" or approved.text != name:
                return None
            name, changed = checker.checked_silero_text(name, voice, platform=platform)
            if changed:
                return None
            phrase = f"{name}: {body}"
            if len(phrase) > limit:
                return None
            approved = checker.check_content(phrase, platform=platform)
            if approved.action != "keep" or approved.text != phrase:
                return None
            # Both the added name and the original body have already passed
            # their independent checks; reject any new match across the join.
            phrase, changed = checker.checked_silero_text(phrase, voice, platform=platform)
            if changed:
                return None
        except (FilteredSynthesis, SileroTextError, mixed_ru_en.MixedInputError):
            return None
    else:
        approved = checker.check_content(name, platform=platform)
        if approved.action != "keep" or approved.text != name:
            return None
        phrase = f"{name}: {body}"
    if len(phrase) > min(limit, MAX_TEXT_LIMIT):
        return None
    checked = checker.check_content(phrase, platform=platform)
    return phrase if checked.action == "keep" and checked.text == phrase else None
