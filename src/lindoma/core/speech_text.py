"""Final spoken text of an accepted message, checked again after every rewrite."""

from __future__ import annotations

from lindoma.core.message_filters import FilterDecision, MessageFilter
from lindoma.tts.silero_text import normalize_silero_text, prepare_silero_speech


def checked_silero_text(text: str, voice_id: str, message_filter: MessageFilter) -> FilterDecision:
    """Return the exact text for ``voice_id``, or a skip when the rewrite is blocked.

    Normalization and number words can spell a blocked word the raw message did not
    contain. The user's cooldown is neither consulted nor started. SileroInputError
    means there is nothing to say or the expanded text is too long.
    """
    decision = message_filter.check_content(normalize_silero_text(text))
    if decision.action == "skip":
        return decision
    decision = message_filter.check_content(prepare_silero_speech(decision.text, voice_id))
    if decision.action == "skip":
        return decision
    # A replacement phrase may contain digits of its own.
    spoken = prepare_silero_speech(decision.text, voice_id)
    final = message_filter.check_content(spoken)
    if final.action == "keep" and final.text != spoken:
        return FilterDecision.skip("replacement_invalid")
    return final
