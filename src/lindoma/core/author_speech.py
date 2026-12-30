"""Render an optional author prefix with the same voice and the message's filters."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from lindoma.core.speech_text import spoken_text
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts.silero_text import SileroInputError

if TYPE_CHECKING:
    from lindoma.core.message_filters import MessageFilter

MAX_NAME = 48


@dataclass
class AuthorState:
    completed: str | None = None
    projected: str | None = None


class SpeechTarget(NamedTuple):
    engine: str
    voice_id: str


class Utterance(NamedTuple):
    text: str
    after: str | None


def _safe_name(raw: str) -> str:
    if not 0 < len(raw) <= MAX_NAME:
        return ""
    name = unicodedata.normalize("NFC", raw)
    if not any(char.isalpha() for char in name):
        return ""
    if not all(char.isalpha() or char.isdecimal() or char in " _-" for char in name):
        return ""
    return name.strip()


def _unchanged(text: str, checker: MessageFilter) -> bool:
    decision = checker.check_content(text)
    return decision.action == "keep" and decision.text == text


def _render_name(name: str, body: str, target: SpeechTarget, checker: MessageFilter) -> str | None:
    phrase = f"{name}: {body}"
    if len(phrase) > MAX_TEXT_LIMIT or not _unchanged(phrase, checker):
        return None
    try:
        # A name the voice cannot prepare alone is not guessed or transliterated.
        rendered_name = spoken_text(name, target.engine, target.voice_id, checker)
        rendered = spoken_text(phrase, target.engine, target.voice_id, checker)
    except SileroInputError:
        return None
    if (
        len(rendered) <= MAX_TEXT_LIMIT
        and _unchanged(rendered_name, checker)
        and _unchanged(rendered, checker)
    ):
        return rendered
    return None


def utterance(
    body: str, user: str, previous: str | None, target: SpeechTarget, checker: MessageFilter
) -> Utterance:
    if not checker.settings.announce_author:
        return Utterance(body, None)
    # A readable prefix must not make an otherwise unreadable viewer message pass.
    rendered_body = spoken_text(body, target.engine, target.voice_id, checker)
    strict = checker.without_replacements()
    decision = strict.check_content(rendered_body)
    if decision.action == "skip":
        raise SileroInputError(decision.reason_code)
    name = _safe_name(user)
    if not name or not _unchanged(name, strict):
        return Utterance(rendered_body, None)
    if name == previous:
        return Utterance(rendered_body, name)
    spoken = _render_name(name, body, target, strict)
    return Utterance(spoken, name) if spoken is not None else Utterance(rendered_body, None)
