"""The eSpeak dictionaries, which eSpeak on Windows opens only by an ASCII path."""

from __future__ import annotations

import ctypes
import os
import platform

from lindoma.core.language import tr


def _short_path(path: str) -> str:
    """Return the 8.3 form of a Windows path; empty when the disk has none."""
    buffer = ctypes.create_unicode_buffer(len(path) + 1)
    ctypes.CDLL("kernel32").GetShortPathNameW(path, buffer, len(buffer))
    return buffer.value


def set_data_path() -> None:
    """Tell phonemizer where they are: without them eSpeak ends the whole program."""
    import espeakng_loader
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    path = str(espeakng_loader.get_data_path())
    if platform.system() != "Windows" or path.isascii():
        EspeakWrapper.set_data_path(path)
        return
    short = _short_path(path)
    if not short or not short.isascii():
        raise RuntimeError(
            tr(
                "Kokoro не работает из папки с русскими буквами. Переместите Lindoma, "
                "например, в C:\\Lindoma.",
                "Kokoro does not work from a folder with non-Latin letters. Move Lindoma, "
                "for example, to C:\\Lindoma.",
            )
        )
    # phonemizer expands a short path; without a path eSpeak reads this variable.
    os.environ["ESPEAK_DATA_PATH"] = short
    EspeakWrapper.set_data_path("")
