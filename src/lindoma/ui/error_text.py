"""Speech failures in the language of the interface."""

from __future__ import annotations

from lindoma.core.settings_store import SettingsFormatError
from lindoma.core.voice_effect import EFFECT_FAILURES, EffectError
from lindoma.tts.silero_errors import FAILURES, TIMEOUT, SileroError
from lindoma.ui.i18n import tr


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
