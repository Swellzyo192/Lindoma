"""Localized and allowlisted status for a typed local Silero failure."""
from lindoma.ui.i18n import tr

_MESSAGES = {
    "no_memory": ("Для Silero не хватает памяти. Закройте лишние программы или выберите другой голос.",
                  "Not enough memory for Silero. Close other programs or choose another voice."),
    "request": ("Некорректный запрос Silero. Проверьте голос и скорость.",
                "Invalid Silero request. Check the voice and speed."),
    "normalization": ("Нет поддерживаемого текста для озвучки Silero.",
                      "No supported text for Silero to speak."),
    "accent": ("Ошибка обработки ударений Silero. Проверьте настройки ударений.",
               "Silero pronunciation processing failed. Check stress settings."),
    "model_input": ("Silero не смог произнести эту фразу. Попробуйте изменить текст.",
                    "Silero could not speak this phrase. Try changing the text."),
    "model_system": ("Ошибка модели Silero. Проверьте локальный пакет или перезапустите движок.",
                     "Silero model error. Check the local pack or restart the engine."),
    "audio": ("Silero вернул некорректный звук.",
              "Silero returned invalid audio."),
    "protocol": ("Ошибка связи с процессом Silero. Попробуйте перезапустить движок.",
                 "Silero worker communication failed. Try restarting the engine."),
    "timeout": ("Silero не ответил вовремя. Проверьте нагрузку.",
                "Silero timed out. Check system load."),
    "cancel": ("Озвучка Silero отменена.", "Silero speech cancelled."),
}


def silero_failure_message(exc: BaseException) -> str:
    """Never interpolate a subprocess/SDK exception into the UI."""
    from lindoma.tts.silero_engine import SileroExpandedLengthError
    if isinstance(exc, SileroExpandedLengthError):
        return tr("После преобразования чисел фраза слишком длинная. Сократите её.",
                  "The phrase is too long after expanding numbers. Shorten it and try again.")
    stage = getattr(exc, "stage_code", None)
    if type(stage) is not str:
        stage = None
    return tr(*_MESSAGES.get(stage, ("Silero не смог создать звук. Проверьте модель и настройки.",
                                     "Silero could not create audio. Check the model and settings.")))


def log_silero_failure(exc: BaseException, scope: str) -> None:
    """Manual/preview diagnostics use the same fixed stage vocabulary as stream."""
    if scope not in ("test", "preview"):
        return
    stage = getattr(exc, "stage_code", None)
    if type(stage) is not str or stage not in _MESSAGES:
        stage = "protocol"
    try:
        from lindoma.core.logger import get_event_logger
        get_event_logger("tts").log("silero_failure", engine="silero", stage=stage, scope=scope)
    except Exception:
        pass
