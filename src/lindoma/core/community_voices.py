"""Voices that the user adds: Piper from Hugging Face, a site or files, Kokoro from files.

The list lives next to the models in ``community_voices.json``. A voice gets an id
of its own, so that it never takes the place of a pinned voice of the same name.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast
from urllib.parse import urljoin, urlsplit

from lindoma.core.model_transport import (
    MAX_MODEL_BYTES,
    MIB,
    PIPER_ORIGINS,
    DownloadError,
    checked_cache_path,
    ensure_https_origin,
    open_public,
    publish_pair,
    stream_artifact,
)
from lindoma.core.settings_store import read_settings, update_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from lindoma.core.voice_downloader import ProgressCallback

HUB = "https://huggingface.co/"
ID_PREFIX = "custom-"
MAX_CONFIG_BYTES = MIB
MAX_LISTING_BYTES = 8 * MIB
_BAD_LISTING = (
    "Hugging Face вернул непонятный список файлов.",
    "Hugging Face returned an unreadable list of files.",
)
_BAD_MODEL = (
    "модель не загружается как голос Piper.",
    "the model does not load as a Piper voice.",
)
_MAX_VOICES = 1000
_MAX_URL = 300
_IMPORT_PREFIX = ".voice-import-"
_ABANDONED_AFTER = 3600  # seconds; a running import takes less
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_PATH = re.compile(
    r"(?:[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}/){0,8}[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}"
)
_FILE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,115}\.[a-z]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_LANGUAGE = re.compile(r"[a-z]{2,3}")
_ESPEAK_VOICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+-]{0,40}")
_PIPER_INPUTS = {"input", "input_lengths", "scales"}


@dataclass(frozen=True)
class CommunityVoice:
    """One ``.onnx`` + ``.onnx.json`` pair at a fixed commit of a repository.

    ``repository`` can also be the address of a site catalog, which has no commit.
    A voice from a file of the user has neither a repository nor a commit.
    A Kokoro voice is a pair of a model and a style file, which takes the place of the config.
    """

    repository: str
    commit: str
    path: str
    language: str
    model_size: int
    model_sha256: str
    config_size: int
    # Hugging Face gives no SHA-256 for a small file; it is known after the installation.
    config_sha256: str = ""
    kokoro_language: str = ""  # the eSpeak language of a Kokoro voice; empty for Piper

    def __post_init__(self) -> None:
        if not (
            self._has_valid_source()
            and _PATH.fullmatch(self.path)
            and (self.path.endswith(".onnx") or self._is_kokoro_file())
            and (not self.language or _LANGUAGE.fullmatch(self.language))
            and 0 < self.model_size <= MAX_MODEL_BYTES
            and _SHA256.fullmatch(self.model_sha256)
            and 0 < self.config_size <= MAX_CONFIG_BYTES
            and (not self.config_sha256 or _SHA256.fullmatch(self.config_sha256))
        ):
            message = "Недопустимая запись голоса."
            raise ValueError(message)

    def _is_kokoro_file(self) -> bool:
        return self.is_local_file and _ESPEAK_VOICE.fullmatch(self.kokoro_language) is not None

    def _has_valid_source(self) -> bool:
        if self.is_local_file:
            return not self.commit and "/" not in self.path and self.pin is not None
        if self.is_from_site:
            return not self.commit and self.pin is not None and is_site_link(self.repository)
        return bool(_REPOSITORY.fullmatch(self.repository) and _COMMIT.fullmatch(self.commit))

    @property
    def is_local_file(self) -> bool:
        return not self.repository

    @property
    def is_from_site(self) -> bool:
        return self.repository.startswith("https://")

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1].rpartition(".")[0]

    @property
    def engine(self) -> str:
        return "kokoro" if self.kokoro_language else "piper"

    @property
    def id(self) -> str:
        source = f"{self.repository}/{self.path}:{self.model_sha256}"
        if self.is_local_file:
            source += f":{self.config_sha256}"
        digest = hashlib.sha256(source.encode()).hexdigest()
        return f"{ID_PREFIX}{self.name[:60]}-{digest[:10]}"

    @property
    def url(self) -> str:
        if self.is_from_site:
            return urljoin(self.repository, f"/{self.path}")
        return f"{HUB}{self.repository}/resolve/{self.commit}/{self.path}"

    @property
    def pin(self) -> tuple[int, str, int, str] | None:
        """The model and config pins, in the order of ``PINNED_VOICES``."""
        if not self.config_sha256:
            return None
        return self.model_size, self.model_sha256, self.config_size, self.config_sha256


def is_site_link(url: str) -> bool:
    """Accept a public form of an address: https, no password, no other port."""
    try:
        ensure_https_origin(url, frozenset({urlsplit(url).hostname or ""}))
    except (DownloadError, ValueError):
        return False
    return len(url) <= _MAX_URL


def custom_name(voice_id: str) -> str | None:
    """Return the file name inside a custom voice id, None for any other id."""
    if not voice_id.startswith(ID_PREFIX):
        return None
    return voice_id.removeprefix(ID_PREFIX).rsplit("-", 1)[0]


def _state_path(directory: Path) -> Path:
    return checked_cache_path(directory, "community_voices.json")


def _parse_state(data: dict[str, Any]) -> dict[str, CommunityVoice]:
    """Skip the entries that a foreign edit has made unusable."""
    voices: dict[str, CommunityVoice] = {}
    records: Any = data.get("voices")
    if not isinstance(records, list):
        return voices
    for record in cast("list[Any]", records):
        try:
            voice = CommunityVoice(**record)
        except (TypeError, ValueError):
            continue
        voices[voice.id] = voice
    return voices


def community_voices(directory: Path) -> dict[str, CommunityVoice]:
    """Every voice of the added repositories by its id, installed or not."""
    try:
        return _parse_state(read_settings(_state_path(directory)))
    except (OSError, ValueError):
        return {}


def community_pin(voice_id: str, directory: Path) -> tuple[int, str, int, str] | None:
    if not voice_id.startswith(ID_PREFIX):
        return None
    voice = community_voices(directory).get(voice_id)
    return voice.pin if voice else None


def _update(directory: Path, edit: Callable[[dict[str, CommunityVoice]], None]) -> None:
    def write(data: dict[str, Any]) -> None:
        voices = _parse_state(data)
        edit(voices)
        if len(voices) > _MAX_VOICES:
            reason = (
                f"в списке может быть не больше {_MAX_VOICES} голосов.",
                f"the list can hold at most {_MAX_VOICES} voices.",
            )
            raise DownloadError(*reason)
        data["voices"] = [asdict(voice) for voice in voices.values()]

    directory.mkdir(parents=True, exist_ok=True)
    update_settings(_state_path(directory), write)


def parse_repository(text: str) -> str:
    """Accept ``owner/name`` and any page of the repository on huggingface.co."""
    repository = "/".join(text.strip().removeprefix(HUB).split("/")[:2])
    if not _REPOSITORY.fullmatch(repository):
        reason = (
            "нужна ссылка на каталог .json или https://huggingface.co/автор/репозиторий.",
            "a link to a .json catalog or https://huggingface.co/author/repository is needed.",
        )
        raise DownloadError(*reason)
    return repository


def _voices_of(repository: str, listing: dict[str, Any]) -> list[CommunityVoice]:
    """Take the complete Piper pairs with acceptable names and sizes."""
    try:
        files = {file["rfilename"]: file for file in listing["siblings"]}
        commit = listing["sha"]
    except (KeyError, TypeError) as exc:
        raise DownloadError(*_BAD_LISTING) from exc
    voices: list[CommunityVoice] = []
    for path, model in files.items():
        config = files.get(f"{path}.json")
        if config is None:
            continue
        language = path.rsplit("/", 1)[-1].split("_")[0]
        try:
            voices.append(
                CommunityVoice(
                    repository=repository,
                    commit=commit,
                    path=path,
                    language=language if _LANGUAGE.fullmatch(language) else "",
                    model_size=model["size"],
                    model_sha256=model["lfs"]["sha256"],
                    config_size=config["size"],
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return voices


def add_repository(
    text: str, directory: Path, check_cancelled: Callable[[], None] | None = None
) -> int:
    """Save the list of voices of a repository; models are not downloaded."""
    repository = parse_repository(text)
    with tempfile.TemporaryDirectory(prefix="lindoma-listing-") as work:
        listing = Path(work) / "listing.json"
        stream_artifact(
            f"{HUB}api/models/{repository}?blobs=true",
            listing,
            origins=frozenset({"huggingface.co"}),
            max_bytes=MAX_LISTING_BYTES,
            check_cancelled=check_cancelled,
        )
        try:
            content: dict[str, Any] = json.loads(listing.read_bytes())
        except (ValueError, RecursionError) as exc:
            raise DownloadError(*_BAD_LISTING) from exc
    found = _voices_of(repository, content)
    if not found:
        reason = (
            "в репозитории нет голосов Piper: пар .onnx и .onnx.json.",
            "the repository has no Piper voices: pairs of .onnx and .onnx.json.",
        )
        raise DownloadError(*reason)
    save_repository(repository, found, directory)
    return len(found)


def save_repository(repository: str, found: list[CommunityVoice], directory: Path) -> None:
    """Replace the voices of the repository; the installed ones keep their pins."""

    def merge(voices: dict[str, CommunityVoice]) -> None:
        _forget(voices, repository, directory)
        for voice in found:
            voices.setdefault(voice.id, voice)

    _update(directory, merge)


def _forget(voices: dict[str, CommunityVoice], repository: str, directory: Path) -> None:
    """Drop the voices that are not installed."""
    for voice in list(voices.values()):
        if voice.repository == repository and not _files_of(voice, directory)[0].is_file():
            del voices[voice.id]


def remove_repository(repository: str, directory: Path) -> None:
    _update(directory, lambda voices: _forget(voices, repository, directory))


def _is_count(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _check_config(path: Path) -> str:
    """Accept only a self-contained eSpeak or text config; return its language."""
    try:
        config = json.loads(path.read_bytes())
        symbols = config["num_symbols"]
        valid = (
            config.get("phoneme_type", "espeak") in ("espeak", "text")
            and _ESPEAK_VOICE.fullmatch(config["espeak"]["voice"]) is not None
            and _is_count(config["audio"]["sample_rate"], 8000, 192000)
            and _is_count(symbols, 1, 65536)
            and _is_count(config["num_speakers"], 1, 65536)
            and len(config["phoneme_id_map"]) > 0
            and all(
                _is_count(number, 0, symbols - 1)
                for numbers in config["phoneme_id_map"].values()
                for number in numbers
            )
        )
        language = config["espeak"]["voice"].split("-")[0]
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
        reason = (
            "файл .onnx.json не похож на конфигурацию Piper.",
            "the .onnx.json file does not look like a Piper configuration.",
        )
        raise DownloadError(*reason) from exc
    if not valid:
        reason = (
            "конфигурация Piper не поддерживается: нужны фонемы espeak или text.",
            "this Piper configuration is not supported: espeak or text phonemes are needed.",
        )
        raise DownloadError(*reason)
    return language if _LANGUAGE.fullmatch(language) else ""


class Session(Protocol):
    """The part of ``onnxruntime.InferenceSession`` in use; the original has no full types."""

    def get_inputs(self) -> Sequence[Any]: ...


def _input_names(session: Session) -> set[str]:
    return {item.name for item in session.get_inputs()}


def _check_model(model: Path, config: Path) -> None:
    """Load the pair once. The model is alone in its folder, so it cannot use other files."""
    from piper_tts.voice import PiperVoice

    try:
        voice = PiperVoice.load(model, config)
    except Exception as exc:
        raise DownloadError(*_BAD_MODEL) from exc
    if not _input_names(voice.session).issuperset(_PIPER_INPUTS):
        raise DownloadError(*_BAD_MODEL)


def install_community_voice(
    voice: CommunityVoice,
    directory: Path,
    on_progress: ProgressCallback | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    """Download, check and publish one voice of an added repository or site."""
    origins, opener = PIPER_ORIGINS, None
    if voice.is_from_site:
        origins, opener = frozenset({urlsplit(voice.url).hostname or ""}), open_public
    config_dest, model_dest = _pair_paths(voice.id, directory)
    with tempfile.TemporaryDirectory(prefix=".voice-download-", dir=directory) as work:
        model = Path(work) / "model" / "model.onnx"
        config = Path(work) / "model.onnx.json"
        model.parent.mkdir()
        stream_artifact(
            f"{voice.url}.json",
            config,
            origins=origins,
            url_opener=opener,
            max_bytes=MAX_CONFIG_BYTES,
            expected_size=voice.config_size,
            expected_sha256=voice.config_sha256 or None,
            check_cancelled=check_cancelled,
        )
        language = _check_config(config)
        stream_artifact(
            voice.url,
            model,
            origins=origins,
            url_opener=opener,
            expected_size=voice.model_size,
            expected_sha256=voice.model_sha256,
            on_progress=on_progress,
            check_cancelled=check_cancelled,
        )
        _check_model(model, config)
        installed = replace(
            voice,
            language=language or voice.language,
            config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
        )
        if check_cancelled is not None:
            check_cancelled()
        publish_pair(config, model, config_dest, model_dest)
    _update(directory, lambda voices: voices.update({installed.id: installed}))


def check_file_name(source: Path) -> None:
    if not _FILE_NAME.fullmatch(source.name):
        reason = (
            "в имени файла допустимы латинские буквы, цифры, точка, дефис и подчёркивание.",
            "a file name can have Latin letters, digits, dots, hyphens and underscores.",
        )
        raise DownloadError(*reason)


@contextmanager
def import_folder(directory: Path) -> Generator[Path]:
    """Give a private folder on the disk of the voices; nothing of it stays after the import."""
    directory.mkdir(parents=True, exist_ok=True)
    _delete_abandoned_imports(directory)
    with tempfile.TemporaryDirectory(prefix=_IMPORT_PREFIX, dir=directory) as work:
        yield Path(work)


def copy_file(source: Path, destination: Path, max_bytes: int, check: Callable[[], None]) -> str:
    """Copy a file of the user and return the SHA-256 of the copy."""
    if not source.is_file():
        reason = (f"нет файла {source.name}.", f"there is no file {source.name}.")
        raise DownloadError(*reason)
    digest = hashlib.sha256()
    written = 0
    with source.open("rb") as original, destination.open("xb") as copy:
        while chunk := original.read(MIB):
            check()
            written += len(chunk)
            if written > max_bytes:
                reason = (
                    f"файл {source.name} больше {max_bytes // MIB} МБ.",
                    f"the file {source.name} is larger than {max_bytes // MIB} MB.",
                )
                raise DownloadError(*reason)
            digest.update(chunk)
            copy.write(chunk)
    return digest.hexdigest()


def import_voice(source: Path, directory: Path, check_cancelled: Callable[[], None]) -> str:
    """Copy a ``.onnx`` with its ``.onnx.json``, check the copy, publish it; return its id."""
    check_file_name(source)
    with import_folder(directory) as work:
        model = work / "model" / "model.onnx"
        config = work / "model.onnx.json"
        model.parent.mkdir()
        config_sha256 = copy_file(
            source.with_name(f"{source.name}.json"), config, MAX_CONFIG_BYTES, check_cancelled
        )
        language = _check_config(config)
        model_sha256 = copy_file(source, model, MAX_MODEL_BYTES, check_cancelled)
        _check_model(model, config)
        voice = CommunityVoice(
            repository="",
            commit="",
            path=source.name,
            language=language,
            model_size=model.stat().st_size,
            model_sha256=model_sha256,
            config_size=config.stat().st_size,
            config_sha256=config_sha256,
        )
        check_cancelled()
        pair = _pair_paths(voice.id, directory)
        save_local_voice(voice, directory, lambda: publish_pair(config, model, *pair))
    return voice.id


def save_local_voice(voice: CommunityVoice, directory: Path, publish: Callable[[], object]) -> None:
    """Record the voice and publish its checked files, or do neither."""
    is_new = voice.id not in community_voices(directory)
    # The record goes first: files without it would be a voice that the window cannot remove.
    _update(directory, lambda voices: voices.update({voice.id: voice}))
    try:
        publish()
    except OSError:
        if is_new:
            remove_local_voice(voice.id, directory)
        raise


def _delete_abandoned_imports(directory: Path) -> None:
    """Delete the working folders that a killed program has left."""
    for folder in directory.glob(f"{_IMPORT_PREFIX}*"):
        if time.time() - folder.stat().st_mtime > _ABANDONED_AFTER:
            shutil.rmtree(folder, ignore_errors=True)


def _pair_paths(voice_id: str, directory: Path) -> tuple[Path, Path]:
    """Return the config and the model, in the order of ``publish_pair``."""
    return (
        checked_cache_path(directory, f"{voice_id}.onnx.json"),
        checked_cache_path(directory, f"{voice_id}.onnx"),
    )


def style_path(voice_id: str, directory: Path) -> Path:
    """Return the place of the style of a Kokoro voice."""
    return checked_cache_path(directory, f"{voice_id}.npy")


def kokoro_model_path(model_sha256: str, directory: Path) -> Path:
    """Return the place of an own Kokoro model; several voices can share it."""
    return checked_cache_path(directory, f"kokoro-{model_sha256[:32]}.onnx")


def _files_of(voice: CommunityVoice, directory: Path) -> list[Path]:
    if voice.engine == "kokoro":
        return [
            kokoro_model_path(voice.model_sha256, directory),
            style_path(voice.id, directory),
        ]
    config, model = _pair_paths(voice.id, directory)
    return [model, config]


def remove_local_voice(voice_id: str, directory: Path) -> None:
    """Delete the copy of an imported voice; the original file is not touched."""
    voices = community_voices(directory)
    voice = voices.pop(voice_id, None)
    if voice is None:
        return
    shared = {path for other in voices.values() for path in _files_of(other, directory)}
    try:
        for path in _files_of(voice, directory):  # the model first: only it can be locked
            if path not in shared:
                path.unlink(missing_ok=True)
    except PermissionError as exc:  # Windows locks a file in use
        reason = (
            "голос сейчас используется. Остановите озвучку или перезапустите Lindoma.",
            "the voice is in use. Stop the stream or restart Lindoma.",
        )
        raise DownloadError(*reason) from exc

    def forget(voices: dict[str, CommunityVoice]) -> None:
        voices.pop(voice_id, None)

    _update(directory, forget)
