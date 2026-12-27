"""Kokoro voices from style files of the user, for the Kokoro package or for an own model."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from lindoma.core.community_voices import (
    MAX_CONFIG_BYTES,
    CommunityVoice,
    Session,
    check_file_name,
    community_voices,
    copy_file,
    import_folder,
    kokoro_model_path,
    save_local_voice,
    style_path,
)
from lindoma.core.model_transport import (
    MAX_MODEL_BYTES,
    DownloadError,
    looks_installed,
    matches_digest,
)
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
_STYLE_SIZE = 256
_STYLE_ROWS = (510, 511, 512)  # one row per number of phonemes

_NO_PACKAGE = (
    "сначала установите пакет Kokoro в каталоге голосов.",
    "install the Kokoro package in the voice catalog first.",
)
_BAD_MODEL = (
    "модель не загружается как модель Kokoro.",
    "the model does not load as a Kokoro model.",
)


class StyleFile(NamedTuple):
    """A file to import: one voice of the Kokoro package or of the given model."""

    path: Path
    language: str
    model: Path | None = None


def language_by_name(name: str) -> str | None:
    """Read the language from a name like ``af_heart``; other names say nothing about it."""
    return KOKORO_LANGUAGES[name[0]] if _VOICE_NAME.fullmatch(name) else None


def uses_package(voice: CommunityVoice) -> bool:
    return voice.model_sha256 == KOKORO_MODEL.sha256


def has_files(
    voice: CommunityVoice, directory: Path, check: Callable[[Path, int, str], bool]
) -> bool:
    """Apply ``looks_installed`` or ``matches_digest`` to the style and to an own model."""
    try:
        return check(style_path(voice.id, directory), voice.config_size, voice.config_sha256) and (
            uses_package(voice)
            or check(
                kokoro_model_path(voice.model_sha256, directory),
                voice.model_size,
                voice.model_sha256,
            )
        )
    except (OSError, ValueError):
        return False


def installed_voices(directory: Path, *, with_package: bool) -> list[CommunityVoice]:
    """List the voices that can speak; most of them need the Kokoro package."""
    return [
        voice
        for voice in community_voices(directory).values()
        if voice.engine == "kokoro"
        and (with_package or not uses_package(voice))
        and has_files(voice, directory, looks_installed)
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
        style = np.array(memoryview(content).cast("f")).reshape(-1, 1, _STYLE_SIZE)
    if (
        style.dtype != np.float32
        or style.shape not in [(rows, 1, _STYLE_SIZE) for rows in _STYLE_ROWS]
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


def _has_kokoro_inputs(session: Session) -> bool:
    shapes: dict[str, list[int]] = {item.name: item.shape for item in session.get_inputs()}
    return (
        shapes.keys() >= {"style", "speed"}
        and not shapes.keys().isdisjoint({"tokens", "input_ids"})
        and shapes["style"][-1:] == [_STYLE_SIZE]
    )


def _check_model(model: Path, style: Path) -> None:
    """Load the model once. It is alone in its folder, so it cannot use other files."""
    from kokoro_onnx import Kokoro

    try:
        kokoro = Kokoro(str(model), str(style))
    except Exception as exc:
        raise DownloadError(*_BAD_MODEL) from exc
    if not _has_kokoro_inputs(kokoro.sess):
        raise DownloadError(*_BAD_MODEL)


def import_style(
    source: StyleFile,
    directory: Path,
    check_cancelled: Callable[[], None],
    *,
    package_installed: bool,
) -> str:
    """Copy a style and its model, check the copies, publish them; return the id of the voice."""
    check_file_name(source.path)
    with import_folder(directory) as work:
        original, style = work / "original", work / "style.npy"
        copy_file(source.path, original, MAX_CONFIG_BYTES, check_cancelled)
        with style.open("xb") as file:
            np.lib.format.write_array(file, _read_style(original), allow_pickle=False)
        model = work / "model" / "model.onnx"
        model_size, model_sha256 = KOKORO_MODEL.size, KOKORO_MODEL.sha256
        if source.model is not None:
            model.parent.mkdir()
            model_sha256 = copy_file(source.model, model, MAX_MODEL_BYTES, check_cancelled)
            model_size = model.stat().st_size
        voice = CommunityVoice(
            repository="",
            commit="",
            path=source.path.name,
            language=source.language.split("-", maxsplit=1)[0],
            model_size=model_size,
            model_sha256=model_sha256,
            config_size=style.stat().st_size,
            config_sha256=hashlib.sha256(style.read_bytes()).hexdigest(),
            kokoro_language=source.language,
        )
        if uses_package(voice):
            if not package_installed:
                raise DownloadError(*_NO_PACKAGE)
        else:
            _check_model(model, style)
        check_cancelled()

        def publish() -> None:
            model_dest = kokoro_model_path(model_sha256, directory)
            is_present = model_dest.is_file() and matches_digest(
                model_dest, model_size, model_sha256
            )
            if not uses_package(voice) and not is_present:
                model.replace(model_dest)
            style.replace(style_path(voice.id, directory))

        save_local_voice(voice, directory, publish)
    return voice.id
