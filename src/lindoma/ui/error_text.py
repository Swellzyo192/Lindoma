"""Speech failures and skipped messages in the language of the interface."""

from __future__ import annotations

from lindoma.core.message_filters import SKIP_REASONS
from lindoma.core.settings_store import SettingsFormatError
from lindoma.core.voice_effect import EFFECT_FAILURES, EffectError
from lindoma.tts.silero_errors import FAILURES, TIMEOUT, SileroError
from lindoma.ui.i18n import tr

_REASONS_EN = {
    "no_alphanumeric": "no letters or digits",
    "cooldown": "the viewer writes too often",
    "link": "a link",
    "blocked_word": "a blocked word",
    "blocked_preset": "a word from a preset",
    "replacement_invalid": "the replacement phrase cannot be used",
    "no_speech": "nothing to say",
    "unreadable": "no letters that this voice reads",
    "input_length": "the message is too long",
    "expanded_length": "too long after the numbers are spelled out",
}


def skip_reason_text(code: str) -> str:
    return tr(SKIP_REASONS[code], _REASONS_EN[code])


def error_text(exc: BaseException) -> str:
    """Explain a failure of a voice; other errors keep their own text."""
    if isinstance(exc, SileroError):
        return tr(*FAILURES[exc.code])
    if isinstance(exc, EffectError):
        return tr(*EFFECT_FAILURES[exc.code])
    if isinstance(exc, SettingsFormatError):
        return tr(
            "Файл настроек повреждён. Исправьте или восстановите settings.json.",
            "The settings file is damaged. Repair or restore settings.json.",
        )
    if isinstance(exc, TimeoutError):
        return tr(*FAILURES[TIMEOUT])
    return str(exc) or type(exc).__name__
