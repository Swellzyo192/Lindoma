"""Final spoken text of an accepted message, checked again after every rewrite."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lindoma.tts.silero_text import (
    SileroInputError,
    normalize_silero_text,
    prepare_silero_speech,
)
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from lindoma.core.message_filters import MessageFilter


def _allowed(text: str, message_filter: MessageFilter) -> str:
    decision = message_filter.check_content(text)
    if decision.action == "skip":
        raise SileroInputError(decision.reason_code)
    return decision.text


def phrase_text(text: str, engine: str, voice_id: str, message_filter: MessageFilter) -> str:
    """Return what the stream would say for this message; SileroInputError when nothing."""
    text = _allowed(text, message_filter)
    if ENGINES[engine].silero_text:
        return checked_silero_text(text, voice_id, message_filter)
    return text


def checked_silero_text(text: str, voice_id: str, message_filter: MessageFilter) -> str:
    """Return the exact text for ``voice_id``; SileroInputError when it must not be spoken.

    Normalization and number words can spell a blocked word the raw message did not
    contain. The user's cooldown is neither consulted nor started.
    """
    text = _allowed(normalize_silero_text(text), message_filter)
    text = _allowed(prepare_silero_speech(text, voice_id), message_filter)
    # A replacement phrase may contain digits of its own.
    spoken = prepare_silero_speech(text, voice_id)
    if _allowed(spoken, message_filter) != spoken:
        code = "replacement_invalid"
        raise SileroInputError(code)
    return spoken
