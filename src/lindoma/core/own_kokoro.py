"""Kokoro voices from style files of the user, for the installed Kokoro model."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from typing import TYPE_CHECKING

import numpy as np

from lindoma.core.community_voices import (
    MAX_CONFIG_BYTES,
    CommunityVoice,
    check_file_name,
    community_voices,
    copy_file,
    import_folder,
    save_local_voice,
    style_path,
)
from lindoma.core.model_transport import DownloadError, looks_installed
from lindoma.core.voice_pins import KOKORO_MODEL

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from numpy.typing import NDArray

STYLE_SUFFIXES = (".npy", ".npz", ".bin")
# The first letter of a Kokoro voice name -> the eSpeak language of its phonemes.
KOKORO_LANGUAGES = {
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-br",
    "z": "zh",
}
_VOICE_NAME = re.compile(r"[abefhijpz][fm]_.+")
_STYLE_ROWS = (510, 511, 512)  # one row per number of phonemes


def language_by_name(name: str) -> str | None:
    """Read the language from a name like ``af_heart``; other names say nothing about it."""
    return KOKORO_LANGUAGES[name[0]] if _VOICE_NAME.fullmatch(name) else None


def has_style(
    voice: CommunityVoice, directory: Path, check: Callable[[Path, int, str], bool]
) -> bool:
    """Apply ``looks_installed`` or ``matches_digest`` to the style of the voice."""
    try:
        return check(style_path(voice.id, directory), voice.config_size, voice.config_sha256)
    except (OSError, ValueError):
        return False


def installed_voices(directory: Path) -> list[CommunityVoice]:
    """List the voices with a style; they speak when the Kokoro package is installed."""
    return [
        voice
        for voice in community_voices(directory).values()
        if voice.engine == "kokoro" and has_style(voice, directory, looks_installed)
    ]


def _parse_style(content: bytes) -> NDArray[np.float32]:
    if zipfile.is_zipfile(io.BytesIO(content)):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            [member] = archive.infolist()
            if member.file_size > MAX_CONFIG_BYTES:
                message = "The style is too large"
                raise ValueError(message)
            content = archive.read(member)
    if content.startswith(np.lib.format.MAGIC_PREFIX):
        style = np.load(io.BytesIO(content), allow_pickle=False)
    else:
        style = np.array(memoryview(content).cast("f")).reshape(-1, 1, 256)
    if (
        style.dtype != np.float32
        or style.shape not in [(rows, 1, 256) for rows in _STYLE_ROWS]
        or not np.isfinite(style).all()
    ):
        message = "Not a Kokoro style"
        raise ValueError(message)
    return style


def _read_style(path: Path) -> NDArray[np.float32]:
    try:
        return _parse_style(path.read_bytes())
    except Exception as exc:  # zipfile and NumPy raise many kinds for a damaged file
        reason = (
            "нужен файл одного голоса Kokoro: числа float32 размером 510 × 1 × 256.",
            "a file of one Kokoro voice is needed: float32 numbers of the shape 510 × 1 × 256.",
        )
        raise DownloadError(*reason) from exc


def import_style(
    source: Path, language: str, directory: Path, check_cancelled: Callable[[], None]
) -> str:
    """Check a style file, save it as ``.npy`` and return the id of the voice."""
    check_file_name(source)
    with import_folder(directory) as work:
        original, style = work / "original", work / "style.npy"
        copy_file(source, original, MAX_CONFIG_BYTES, check_cancelled)
        with style.open("xb") as file:
            np.lib.format.write_array(file, _read_style(original), allow_pickle=False)
        voice = CommunityVoice(
            repository="",
            commit="",
            path=source.name,
            language=language.split("-", maxsplit=1)[0],
            model_size=KOKORO_MODEL.size,
            model_sha256=KOKORO_MODEL.sha256,
            config_size=style.stat().st_size,
            config_sha256=hashlib.sha256(style.read_bytes()).hexdigest(),
            kokoro_language=language,
        )
        check_cancelled()
        destination = style_path(voice.id, directory)
        save_local_voice(voice, directory, lambda: style.replace(destination))
    return voice.id
