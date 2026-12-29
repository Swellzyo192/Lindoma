"""Final spoken text of an accepted message, checked again after every rewrite."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lindoma.chat.listeners import clamp_text
from lindoma.core import mention_speech
from lindoma.core.stress import apply_stress, english_words, replace_english
from lindoma.core.text_limits import MAX_RAW_CHAT, MAX_TEXT_LIMIT
from lindoma.tts.silero_text import (
    SileroInputError,
    normalize_silero_text,
    prepare_silero_speech,
)
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from collections.abc import Mapping

    from lindoma.core.message_filters import MessageFilter


def _allowed(text: str, message_filter: MessageFilter) -> str:
    decision = message_filter.check_content(text)
    if decision.action == "skip":
        raise SileroInputError(decision.reason_code)
    return decision.text


def checked_prefix(text: str, limit: int, message_filter: MessageFilter) -> str:
    """Reject a clipped prefix if it would require another replacement."""
    normalized = clamp_text(text, MAX_RAW_CHAT)
    prefix = mention_speech.safe_prefix(normalized, limit, message_filter.platform)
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
    prefix = checked_prefix(approved_message(text, message_filter), limit, message_filter)
    return spoken_text(prefix, engine, voice_id, message_filter)


def approved_message(text: str, message_filter: MessageFilter) -> str:
    if len(text) > MAX_RAW_CHAT:
        code = "input_length"
        raise SileroInputError(code)
    return _allowed(clamp_text(text, MAX_RAW_CHAT), message_filter)


def checked_mentions(text: str, voice_id: str, message_filter: MessageFilter) -> str:
    """Render the approved mention prefix and check the text it introduces."""
    if "@" in text:
        text = mention_speech.render(
            text,
            mention_speech.load(),
            russian=mention_speech.is_russian_voice(voice_id),
            platform=message_filter.platform,
        )
        text = _allowed(text, message_filter)
    if len(text) > MAX_TEXT_LIMIT:
        code = "expanded_length"
        raise SileroInputError(code)
    return text


def checked_english(
    text: str, message_filter: MessageFilter, words: Mapping[str, str] | None = None
) -> str:
    """Apply only the streamer's own words, including to a safe replacement once."""
    if not any(char.isascii() and char.isalpha() for char in text):
        return text
    entries = english_words() if words is None else words
    for _ in range(2):
        spoken = replace_english(text, entries)
        if spoken == text:
            return text
        if len(spoken) > MAX_TEXT_LIMIT:
            code = "expanded_length"
            raise SileroInputError(code)
        text = _allowed(spoken, message_filter)
        if text == spoken:
            return text
    code = "replacement_invalid"
    raise SileroInputError(code)


def spoken_text(text: str, engine: str, voice_id: str, message_filter: MessageFilter) -> str:
    """Return the text for the engine of an accepted message; SileroInputError when nothing."""
    text = checked_mentions(_allowed(text, message_filter), voice_id, message_filter)
    if engine == "silero" and voice_id in ENGINES[engine].voice_ids():
        text = checked_english(text, message_filter)
    if ENGINES[engine].silero_text:
        text = checked_silero_text(text, voice_id, message_filter)
    return _allowed(apply_stress(text, voice_id), message_filter)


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
