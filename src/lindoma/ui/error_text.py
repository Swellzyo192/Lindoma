"""Speech failures and skipped messages in the language of the interface."""

from __future__ import annotations

from lindoma.core.message_filters import SKIP_REASONS
from lindoma.core.model_transport import DownloadError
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
    """Explain a failure of a voice or a download; other errors keep their own text."""
    if isinstance(exc, SileroError):
        texts = FAILURES[exc.code]
    elif isinstance(exc, DownloadError):
        texts = (str(exc), exc.english)
    elif isinstance(exc, EffectError):
        texts = EFFECT_FAILURES[exc.code]
    elif isinstance(exc, SettingsFormatError):
        texts = (
            "Файл настроек повреждён. Исправьте или восстановите settings.json.",
            "The settings file is damaged. Repair or restore settings.json.",
        )
    elif isinstance(exc, TimeoutError):
        texts = FAILURES[TIMEOUT]
    else:
        return str(exc) or type(exc).__name__
    return tr(*texts)
