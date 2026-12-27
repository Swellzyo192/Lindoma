"""Speech failures in the language of the interface."""

from __future__ import annotations

from lindoma.core.model_transport import DownloadError
from lindoma.core.settings_store import SettingsFormatError
from lindoma.core.voice_effect import EFFECT_FAILURES, EffectError
from lindoma.tts.silero_errors import FAILURES, TIMEOUT, SileroError
from lindoma.ui.i18n import tr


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
