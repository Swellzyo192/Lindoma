"""Why Silero cannot speak: stable codes for the log and texts for people."""

from __future__ import annotations

import errno

NOT_INSTALLED = "not_installed"
DAMAGED = "damaged"
FOLDER_INCOMPLETE = "folder_incomplete"
LONG_PATH = "long_path"
UNSUPPORTED_SYSTEM = "unsupported_system"
NO_MEMORY = "no_memory"
PROCESS_FAILED = "process_failed"
TIMEOUT = "timeout"
PHRASE = "phrase"
BUSY = "busy"
CANCELLED = "cancelled"

FAILURES: dict[str, tuple[str, str]] = {
    NOT_INSTALLED: (
        "Silero не установлен. Установите пакет Silero в каталоге голосов.",
        "Silero is not installed. Install the Silero package in the voice catalog.",
    ),
    DAMAGED: (
        "Файлы Silero повреждены или неполны. Установите пакет заново в каталоге голосов.",
        "The Silero files are damaged or incomplete. Install the package again in the catalog.",
    ),
    FOLDER_INCOMPLETE: (
        "В папке нет нужных файлов Silero или они повреждены. Подготовьте её заново.",
        "The folder lacks Silero files or they are damaged. Prepare it again.",
    ),
    LONG_PATH: (
        "Путь к папке Lindoma слишком длинный. Переместите её, например, в C:\\Lindoma.",
        "The path of the Lindoma folder is too long. Move it, for example, to C:\\Lindoma.",
    ),
    UNSUPPORTED_SYSTEM: (
        "Silero работает на 64-битных Windows и Linux, под Linux нужен Python 3.12.",
        "Silero runs on 64-bit Windows and Linux; Linux needs Python 3.12.",
    ),
    NO_MEMORY: (
        "Для Silero не хватает памяти. Закройте лишние программы или выберите другой голос.",
        "Not enough memory for Silero. Close other programs or choose another voice.",
    ),
    PROCESS_FAILED: (
        "Процесс Silero не запустился или завершился. Проверьте, не блокирует ли его антивирус.",
        "The Silero process did not start or crashed. Check that the antivirus does not block it.",
    ),
    TIMEOUT: (
        "Голос не ответил вовремя: компьютер перегружен. Закройте тяжёлые программы.",
        "The voice did not answer in time: the computer is overloaded. Close heavy programs.",
    ),
    PHRASE: (
        "Silero не смог произнести эту фразу.",
        "Silero could not speak this phrase.",
    ),
    BUSY: (
        "Silero занят предыдущей фразой.",
        "Silero is busy with the previous phrase.",
    ),
    CANCELLED: ("Озвучка Silero отменена.", "Silero speech was cancelled."),
}


class SileroError(RuntimeError):
    """A failure of the Silero package or process; ``code`` is a key of FAILURES."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(FAILURES[code][0])


def start_failure(exc: OSError) -> str:
    """Return the code for a process that the system did not start."""
    return NO_MEMORY if exc.errno == errno.ENOMEM else PROCESS_FAILED
