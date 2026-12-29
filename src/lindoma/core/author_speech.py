"""Announce the author only within the approved utterance."""

from __future__ import annotations

import unicodedata
from enum import StrEnum
from typing import TYPE_CHECKING, NamedTuple

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.core.speech_text import checked_mentions, spoken_text
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.known_nickname import pronounce
from lindoma.tts.silero_engine import SILERO_VOICE_IDS
from lindoma.tts.silero_text import SileroInputError
from lindoma.user_paths import current

if TYPE_CHECKING:
    from typing import Any

    from lindoma.core.message_filters import MessageFilter


class AuthorMode(StrEnum):
    NEVER = "never"
    ALWAYS = "always"
    CHANGE = "change"


class AuthorOptions(NamedTuple):
    mode: AuthorMode
    latin_names: bool


def load_options() -> AuthorOptions:
    data = read_settings(current().settings_file)
    try:
        mode = AuthorMode(data.get("author_speech"))
    except ValueError:
        mode = AuthorMode.NEVER
    return AuthorOptions(mode, data.get("author_latin_names") is True)


def load() -> AuthorMode:
    return load_options().mode


def save(mode: AuthorMode, *, latin_names: bool | None = None) -> None:
    def apply(data: dict[str, Any]) -> None:
        data["author_speech"] = mode.value
        if latin_names is not None:
            data["author_latin_names"] = latin_names

    update_settings(current().settings_file, apply)


class Utterance(NamedTuple):
    text: str
    after: str | None


MAX_NAME = 48


def _safe_name(name: str) -> str:
    if not 0 < len(name) <= MAX_NAME or not any(c.isalpha() for c in name):
        return ""
    if not all(c.isalpha() or c.isdecimal() or c in " _-" for c in name):
        return ""
    return unicodedata.normalize("NFC", name).strip()


class SpeechTarget(NamedTuple):
    engine: str
    voice: str


def _unchanged(text: str, checker: MessageFilter) -> bool:
    decision = checker.check_content(text)
    return decision.action == "keep" and decision.text == text


def _readable_name(name: str, voice: str) -> bool:
    if voice.startswith(("silero_ru_", "silero_cis_ru_")):
        return (
            all(
                not ch.isalpha() or ch.casefold() in "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
                for ch in name
            )
            and "неизвестное слово" not in name
        )
    return bool(name)


def _adapt_name(name: str, target: SpeechTarget, *, latin_names: bool) -> str | None:
    if (
        latin_names
        and target.engine == "silero"
        and target.voice in SILERO_VOICE_IDS
        and any(char.isascii() and char.isalpha() for char in name)
    ):
        return pronounce(name)
    return name


def _with_name(
    body: str, name: str, target: SpeechTarget, checker: MessageFilter, *, latin_names: bool
) -> str | None:
    name = name.replace("_", " ")
    try:
        body = checked_mentions(body, target.voice, checker)
        original = f"{name}: {body}"
        if len(original) > MAX_TEXT_LIMIT or not _unchanged(original, checker):
            return None
        adapted = _adapt_name(name, target, latin_names=latin_names)
        if adapted is None:
            return None
        phrase = f"{adapted}: {body}"
        if phrase != original and (
            len(phrase) > MAX_TEXT_LIMIT
            or not _unchanged(adapted, checker)
            or not _unchanged(phrase, checker)
        ):
            return None
        # A readable name must not make an otherwise unreadable body speakable.
        spoken_text(body, target.engine, target.voice, checker)
        rendered_name = spoken_text(adapted, target.engine, target.voice, checker)
        rendered = spoken_text(phrase, target.engine, target.voice, checker)
    except SileroInputError:
        return None
    valid = (
        _readable_name(rendered_name, target.voice)
        and len(rendered) <= MAX_TEXT_LIMIT
        and _unchanged(rendered_name, checker)
        and _unchanged(rendered, checker)
    )
    return phrase if valid else None


class AuthorAnnouncements:
    def __init__(
        self, mode: AuthorMode, strict: MessageFilter | None = None, *, latin_names: bool = False
    ) -> None:
        self.mode = mode
        self.latin_names = latin_names
        self.strict = strict
        self.completed: str | None = None
        self.projected: str | None = None

    @classmethod
    def from_settings(cls, checker: MessageFilter) -> AuthorAnnouncements:
        options = load_options()
        strict = checker.without_replacements() if options.mode != AuthorMode.NEVER else None
        return cls(options.mode, strict, latin_names=options.latin_names)

    def utterance(
        self, body: str, user: str, previous: str | None, target: SpeechTarget
    ) -> Utterance:
        if self.strict is None:
            return Utterance(body, None)
        name = _safe_name(user)
        if not name or not _unchanged(name, self.strict):
            return Utterance(body, None)
        key = name.casefold()
        if self.mode == AuthorMode.CHANGE and previous == key:
            return Utterance(body, key)
        if self.latin_names and user != name and not _unchanged(user, self.strict):
            return Utterance(body, None)
        composed = _with_name(body, name, target, self.strict, latin_names=self.latin_names)
        return Utterance(composed, key) if composed else Utterance(body, None)
