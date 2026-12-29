"""Select portable profile data for a clean, side-by-side upgrade."""

from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import parse_qsl, urlsplit

from lindoma.core.community_voices import community_voices, kokoro_model_path, style_path
from lindoma.core.piper_assets import PINNED_VOICES
from lindoma.core.voice_pins import (
    KOKORO_MODEL,
    KOKORO_RU_DIMA_MODEL,
    KOKORO_RU_MODEL,
    KOKORO_RU_STYLES,
    KOKORO_STYLES,
    SILERO_CIS_MODEL,
    SILERO_STRESS,
)
from lindoma.portable.upgrade_paths import checked_entry
from lindoma.tts.silero_assets import RU, runtime_matches_lock

if TYPE_CHECKING:
    from collections.abc import Iterator

_METADATA_LIMIT = 8 * 1024 * 1024
_POINTER_LIMIT = 64
_CONFIG = ("settings.json", "calibration.json", "voice_index.json")
_MODEL_SUFFIXES = {".onnx", ".bin", ".npy", ".npz", ".pt"}
_MODEL_METADATA = {"manifest.json", "community_voices.json"}
_SECRET_HINTS = (
    "token",
    "secret",
    "password",
    "passwd",
    "apikey",
    "credential",
    "cookie",
    "authorization",
    "sessionkey",
)
_SILERO = Path("cache/silero")
_RUNTIME_LOCK = Path("src/lindoma/tts/assets/silero-runtime.json")
_SILERO_PINS = (RU.model, SILERO_CIS_MODEL, SILERO_STRESS)
_PINNED_MODELS = (
    *((_SILERO, pin) for pin in _SILERO_PINS),
    (Path("cache/kokoro"), KOKORO_MODEL),
    (Path("cache/kokoro"), KOKORO_STYLES),
    *(
        (Path("cache/kokoro_ru"), pin)
        for pin in (KOKORO_RU_DIMA_MODEL, KOKORO_RU_MODEL, *KOKORO_RU_STYLES.values())
    ),
)


def _exists(path: Path) -> bool:
    try:
        checked_entry(path)
    except FileNotFoundError:
        return False
    return True


def _directory(path: Path) -> None:
    if not stat.S_ISDIR(checked_entry(path).st_mode):
        message = "Expected a profile directory."
        raise ValueError(message)


def _file(path: Path) -> None:
    if not stat.S_ISREG(checked_entry(path).st_mode):
        message = "Expected a profile file."
        raise ValueError(message)


def _secret_field(key: str) -> bool:
    normalized = key.casefold().replace("_", "").replace("-", "")
    return any(hint in normalized for hint in _SECRET_HINTS)


def _reject_credentials() -> None:
    message = "Profile metadata contains credentials; remove them from an offline backup first."
    raise ValueError(message)


def _check_url(value: str) -> None:
    if value.casefold().startswith(("https://", "http://")):
        parts = urlsplit(value)
        if parts.username is not None or parts.password is not None:
            _reject_credentials()
        if any(_secret_field(key) and entry for key, entry in parse_qsl(parts.query)):
            _reject_credentials()


def _check_privacy(value: object) -> None:
    if isinstance(value, dict):
        for key, entry in cast("dict[str, object]", value).items():
            if _secret_field(key) and entry:
                _reject_credentials()
            _check_privacy(entry)
    elif isinstance(value, list):
        for entry in cast("list[object]", value):
            _check_privacy(entry)
    elif isinstance(value, str):
        _check_url(value)


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        message = "Duplicate profile metadata keys."
        raise ValueError(message)
    return result


def _read_metadata(path: Path) -> object:
    _file(path)
    with path.open("rb") as reader:
        raw = reader.read(_METADATA_LIMIT + 1)
    if len(raw) > _METADATA_LIMIT:
        message = "Profile metadata exceeds the size limit."
        raise ValueError(message)
    try:
        return cast("object", json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_pairs))
    except (ValueError, RecursionError) as exc:
        message = "Profile metadata contains malformed JSON."
        raise ValueError(message) from exc


def _metadata(path: Path) -> None:
    value = _read_metadata(path)
    if not isinstance(value, (dict, list)):
        message = "Profile metadata must contain a JSON object or list."
        raise TypeError(message)
    try:
        _check_privacy(cast("dict[str, object] | list[object]", value))
    except RecursionError as exc:
        message = "Profile metadata exceeds the nesting limit."
        raise ValueError(message) from exc


def _model_files(directory: Path) -> Iterator[Path]:
    if not _exists(directory):
        return
    _directory(directory)
    for path in sorted(directory.iterdir()):
        name = path.name.casefold()
        if name.endswith(".onnx.json") or name in _MODEL_METADATA:
            _metadata(path)
            yield path
        elif path.suffix.casefold() in _MODEL_SUFFIXES:
            _file(path)
            yield path


def _active_runtime(directory: Path) -> Path | None:
    pointer = directory / "active.txt"
    if not _exists(pointer):
        return None
    _file(pointer)
    with pointer.open("rb") as reader:
        raw = reader.read(_POINTER_LIMIT)
    name = raw.decode("ascii").strip()
    if (
        len(raw) == _POINTER_LIMIT
        or not name.startswith("runtime-")
        or not name.removeprefix("runtime-").isalnum()
    ):
        message = "Invalid active Silero runtime pointer."
        raise ValueError(message)
    generation = directory / name
    _directory(generation)
    _file(generation / "runtime-tree.sha256")
    _file(generation / "python.exe")
    return generation


def _runtime_files(directory: Path) -> Iterator[Path]:
    yield directory
    for path in sorted(directory.iterdir()):
        if path.name == "__pycache__" or path.suffix == ".pyc":
            continue
        if path.name.casefold().startswith(".env") or path.suffix.casefold() in {
            ".log",
            ".tmp",
            ".part",
        }:
            message = "Unexpected private or temporary file in committed Silero runtime."
            raise ValueError(message)
        if stat.S_ISDIR(checked_entry(path).st_mode):
            yield from _runtime_files(path)
        else:
            yield path


def _silero_files(directory: Path) -> Iterator[Path]:
    if not _exists(directory):
        return
    _directory(directory)
    for pin in _SILERO_PINS:
        path = directory / pin.url.rpartition("/")[2]
        if _exists(path):
            _file(path)
            yield path
    if generation := _active_runtime(directory):
        yield directory / "active.txt"
        yield from _runtime_files(generation)


def plan_profile(old: Path) -> list[Path]:
    paths: list[Path] = []
    for name in _CONFIG:
        path = old / "config" / name
        if _exists(path):
            _metadata(path)
            paths.append(path)
    for directory in ("models", "cache/piper", "cache/kokoro", "cache/kokoro_ru"):
        paths.extend(_model_files(old / directory))
    paths.extend(_silero_files(old / _SILERO))
    return [path.relative_to(old) for path in paths]


def _check_pin(path: Path, size: int, sha256: str) -> None:
    if not _exists(path):
        return
    if checked_entry(path).st_size == size:
        with path.open("rb") as reader:
            if hashlib.file_digest(reader, "sha256").hexdigest() == sha256:
                return
    message = "A copied model differs from its pinned size or SHA-256."
    raise ValueError(message)


def _verify_model_pins(candidate: Path) -> None:
    for directory, pin in _PINNED_MODELS:
        _check_pin(candidate / directory / pin.url.rpartition("/")[2], pin.size, pin.sha256)
    for voice, (size, digest, config_size, config_digest) in PINNED_VOICES.items():
        directory = candidate / "cache/piper"
        _check_pin(directory / f"{voice}.onnx", size, digest)
        _check_pin(directory / f"{voice}.onnx.json", config_size, config_digest)


def _verify_custom_pins(candidate: Path) -> None:
    directory = candidate / "cache/piper"
    if not _exists(directory / "community_voices.json"):
        return
    for voice in community_voices(directory).values():
        if voice.engine == "kokoro":
            model = kokoro_model_path(voice.model_sha256, directory)
            config = style_path(voice.id, directory)
        else:
            model = directory / f"{voice.id}.onnx"
            config = directory / f"{voice.id}.onnx.json"
        _check_pin(model, voice.model_size, voice.model_sha256)
        if voice.config_sha256:
            _check_pin(config, voice.config_size, voice.config_sha256)


def verify_profile(candidate: Path) -> None:
    plan_profile(candidate)
    _verify_model_pins(candidate)
    _verify_custom_pins(candidate)
    if generation := _active_runtime(candidate / _SILERO):
        lock = _read_metadata(candidate / _RUNTIME_LOCK)
        if not isinstance(lock, dict) or not runtime_matches_lock(
            generation, cast("dict[str, object]", lock)
        ):
            message = "The copied Silero runtime does not match the new release lock."
            raise ValueError(message)
