"""Experimental Test Chat pronunciation; stream intake never selects this path."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from lindoma.core.speech_text import approved_message, checked_mentions, checked_prefix, phrase_text
from lindoma.core.stress import apply_stress
from lindoma.tts.mixed_ru_en import reject_residual_address, render
from lindoma.tts.silero_engine import SILERO_VOICE_IDS
from lindoma.tts.silero_text import SileroInputError, normalize_silero_text, prepare_silero_speech

if TYPE_CHECKING:
    from lindoma.core.message_filters import MessageFilter


class PreviewPhrase(NamedTuple):
    spoken: str
    display: str


def _prepared(text: str, voice: str, policy: MessageFilter) -> tuple[str, bool]:
    normalized = normalize_silero_text(render(text))
    approved = approved_message(normalized, policy)
    if approved != normalized:
        return approved, False
    spoken = apply_stress(prepare_silero_speech(approved, voice), voice)
    final = approved_message(spoken, policy)
    return final, final == spoken


def prepare_preview(
    text: str, engine: str, voice_id: str, policy: MessageFilter, *, mixed: bool
) -> PreviewPhrase:
    limit = policy.settings.test_text_limit
    if not mixed or engine != "silero" or voice_id not in SILERO_VOICE_IDS:
        spoken = phrase_text(text, engine, voice_id, policy, limit=limit)
        return PreviewPhrase(spoken, spoken)
    allowed = approved_message(text, policy)
    reject_residual_address(allowed)
    prefix = checked_prefix(allowed, limit, policy)
    spoken, exact = _prepared(checked_mentions(prefix, voice_id, policy), voice_id, policy)
    if exact:
        return PreviewPhrase(spoken, prefix)
    spoken, exact = _prepared(spoken, voice_id, policy)
    if not exact:
        code = "replacement_invalid"
        raise SileroInputError(code)
    return PreviewPhrase(spoken, spoken)
