"""Final spoken text of an accepted message, checked again after every rewrite."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lindoma.chat.listeners import clamp_text
from lindoma.core.stress import apply_stress, load_dictionary, replace_english
from lindoma.core.text_limits import MAX_RAW_CHAT, MAX_TEXT_LIMIT
from lindoma.tts.silero_text import (
    EXPANDED_LENGTH,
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


def checked_prefix(text: str, limit: int, message_filter: MessageFilter) -> str:
    """Reject a clipped prefix if it would require another replacement."""
    prefix = clamp_text(text, limit)
    if prefix != text and _allowed(prefix, message_filter) != prefix:
        code = "replacement_invalid"
        raise SileroInputError(code)
    return prefix


def phrase_text(
    text: str,
    engine: str,
    voice_id: str,
    message_filter: MessageFilter,
    *,
    limit: int = MAX_TEXT_LIMIT,
) -> str:
    """Moderate the full message, then prepare only the approved prefix."""
    if len(text) > MAX_RAW_CHAT:
        code = "input_length"
        raise SileroInputError(code)
    allowed = _allowed(clamp_text(text, MAX_RAW_CHAT), message_filter)
    prefix = checked_prefix(allowed, limit, message_filter)
    return spoken_text(prefix, engine, voice_id, message_filter)


def _checked_english(text: str, words: dict[str, str], message_filter: MessageFilter) -> str:
    # A moderation replacement can itself contain a dictionary word.
    for _ in range(2):
        spoken = replace_english(text, words)
        if spoken == text:
            return text
        if len(spoken) > MAX_TEXT_LIMIT:
            raise SileroInputError(EXPANDED_LENGTH)
        text = _allowed(spoken, message_filter)
        if text == spoken:
            return text
    code = "replacement_invalid"
    raise SileroInputError(code)


def spoken_text(text: str, engine: str, voice_id: str, message_filter: MessageFilter) -> str:
    """Return the text for the engine of an accepted message; SileroInputError when nothing."""
    words = None
    if (
        engine == "silero"
        and any(char.isascii() and char.isalpha() for char in text)
        and voice_id in ENGINES[engine].voice_ids()
    ):
        words = load_dictionary(for_speech=True)
        text = _checked_english(text, words, message_filter)
    if ENGINES[engine].silero_text:
        text = checked_silero_text(text, voice_id, message_filter)
    stressed = apply_stress(text, voice_id, words)
    return _allowed(stressed, message_filter) if stressed != text else text


def checked_silero_text(text: str, voice_id: str, message_filter: MessageFilter) -> str:
    """Return the exact text for ``voice_id``; SileroInputError when it must not be spoken.

    Normalization and number words can spell a blocked word the raw message did not
    contain. The user's cooldown is neither consulted nor started.
    """
    text = _allowed(normalize_silero_text(text), message_filter)
    text = _allowed(prepare_silero_speech(text, voice_id), message_filter)
    spoken = prepare_silero_speech(text, voice_id)
    if _allowed(spoken, message_filter) != spoken:
        code = "replacement_invalid"
        raise SileroInputError(code)
    return spoken
