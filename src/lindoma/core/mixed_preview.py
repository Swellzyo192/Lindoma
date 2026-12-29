"""Experimental Test Chat pronunciation; stream intake never selects this path."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from lindoma.core.english_aliases import AliasError, load_aliases
from lindoma.core.mention_speech import mention_spans
from lindoma.core.speech_text import (
    approved_message,
    checked_english,
    checked_mentions,
    checked_prefix,
    phrase_text,
)
from lindoma.core.stress import apply_stress, english_words
from lindoma.tts.mixed_ru_en import reject_residual_address, render
from lindoma.tts.silero_engine import SILERO_VOICE_IDS
from lindoma.tts.silero_text import SileroInputError, normalize_silero_text, prepare_silero_speech

if TYPE_CHECKING:
    from collections.abc import Mapping

    from lindoma.core.english_aliases import AliasBook
    from lindoma.core.message_filters import MessageFilter


class PreviewPhrase(NamedTuple):
    spoken: str
    display: str


def _prepared(
    text: str, voice: str, policy: MessageFilter, aliases: AliasBook, shared: Mapping[str, str]
) -> tuple[str, bool]:
    text = checked_english(text, policy, shared)
    normalized = normalize_silero_text(render(text, aliases))
    approved = approved_message(normalized, policy)
    if approved != normalized:
        return approved, False
    spoken = apply_stress(prepare_silero_speech(approved, voice), voice)
    final = approved_message(spoken, policy)
    return final, final == spoken


def _ends_token(text: str, end: int) -> bool:
    while end < len(text) and text[end] in ".,:;!?)]}»":
        end += 1
    return end == len(text) or text[end].isspace()


def _spoken_handles(text: str, platform: str | None) -> str:
    """Split name components only inside a validated handle, never host labels."""
    if "." not in text or "@" not in text or platform == "twitch":
        return text
    parts: list[str] = []
    pos = 0
    for start, end in mention_spans(text, platform):
        name = text[start:end]
        if "." not in name or not _ends_token(text, end):
            continue
        parts.extend((text[pos:start], name.replace(".", "_")))
        pos = end
    return "".join(parts) + text[pos:]


def prepare_preview(
    text: str, engine: str, voice_id: str, policy: MessageFilter, *, mixed: bool
) -> PreviewPhrase:
    limit = policy.settings.test_text_limit
    if not mixed or engine != "silero" or voice_id not in SILERO_VOICE_IDS:
        spoken = phrase_text(text, engine, voice_id, policy, limit=limit)
        return PreviewPhrase(spoken, spoken)
    allowed = approved_message(text, policy)
    source = _spoken_handles(allowed, policy.platform)
    reject_residual_address(source)
    prefix = checked_prefix(allowed, limit, policy)
    if prefix != allowed:
        source = _spoken_handles(prefix, policy.platform)
    try:
        aliases = load_aliases()
    except AliasError as exc:
        code = "english_aliases_invalid"
        raise SileroInputError(code) from exc
    source = checked_mentions(source, voice_id, policy)
    shared = english_words()
    spoken, exact = _prepared(source, voice_id, policy, aliases, shared)
    if exact:
        return PreviewPhrase(spoken, prefix)
    spoken, exact = _prepared(spoken, voice_id, policy, aliases, shared)
    if not exact:
        code = "replacement_invalid"
        raise SileroInputError(code)
    return PreviewPhrase(spoken, spoken)
