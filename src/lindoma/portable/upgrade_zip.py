"""Validate an already authenticated portable ZIP for side-by-side extraction."""

from __future__ import annotations

import stat
from pathlib import Path
from typing import TYPE_CHECKING

from lindoma.portable.upgrade_paths import check_name, name_key

if TYPE_CHECKING:
    from zipfile import ZipFile, ZipInfo

_MARKERS = frozenset({"lindoma.bat", "lindoma.exe", "build_info.json", "python/python.exe"})
_MUTABLE = frozenset({"config", "cache", "logs", "models"})
_MAX_LAUNCHER_DEPTH = 2
_MAX_ENTRIES = 150_000
_MAX_BYTES = 16 * 1024**3


def _parts(info: ZipInfo) -> tuple[str, ...]:
    name = info.filename.removesuffix("/")
    parts = tuple(name.split("/"))
    if not name or info.filename != info.orig_filename:
        message = "Invalid archive name."
        raise ValueError(message)
    for part in parts:
        check_name(part)
    kind = stat.S_IFMT(info.external_attr >> 16)
    if kind not in {0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG} or (
        info.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        message = "Unsupported link or special archive member."
        raise ValueError(message)
    return parts


def _root(entries: list[tuple[tuple[str, ...], ZipInfo]]) -> tuple[str, ...]:
    launchers = [
        parts for parts, info in entries if parts[-1].lower() == "lindoma.bat" and not info.is_dir()
    ]
    if len(launchers) != 1 or len(launchers[0]) > _MAX_LAUNCHER_DEPTH:
        message = "Expected one flat or singly-prefixed portable launcher."
        raise ValueError(message)
    return launchers[0][:-1]


def _remember(parts: tuple[str, ...], info: ZipInfo, seen: dict[str, tuple[str, bool]]) -> None:
    for i in range(1, len(parts) + 1):
        name = "/".join(parts[:i])
        entry = (name, i < len(parts) or info.is_dir())
        if seen.setdefault(name_key(name), entry) != entry:
            message = "Ambiguous archive member spelling or file/directory conflict."
            raise ValueError(message)


def _validate_data(parts: tuple[str, ...], info: ZipInfo) -> None:
    if not parts:
        message = "Invalid archive root directory."
        raise ValueError(message)
    if parts == ("models", "manifest.json") or (parts == ("models",) and info.is_dir()):
        return
    if parts[0].lower() in _MUTABLE or any(
        p.lower() == ".env" or p.lower().endswith(".log") for p in parts
    ):
        message = "Portable ZIP contains user data or logs."
        raise ValueError(message)


def _entries(archive: ZipFile) -> list[tuple[tuple[str, ...], ZipInfo]]:
    items = archive.infolist()
    if len(items) > _MAX_ENTRIES or sum(i.file_size for i in items) > _MAX_BYTES:
        message = "Portable archive exceeds staging limits."
        raise ValueError(message)
    return [(_parts(item), item) for item in items]


def archive_files(archive: ZipFile) -> dict[Path, ZipInfo]:
    entries = _entries(archive)
    prefix = _root(entries)
    files: dict[Path, ZipInfo] = {}
    seen: dict[str, tuple[str, bool]] = {}
    explicit: set[str] = set()
    for original, info in entries:
        if original[: len(prefix)] != prefix:
            message = "Mixed ZIP roots."
            raise ValueError(message)
        if original == prefix and info.is_dir():
            continue
        parts = original[len(prefix) :]
        _validate_data(parts, info)
        _remember(parts, info, seen)
        key = name_key("/".join(parts))
        if key in explicit:
            message = "Duplicate ZIP member."
            raise ValueError(message)
        explicit.add(key)
        if not info.is_dir():
            files[Path(*parts)] = info
    if not _MARKERS.issubset(name_key(path.as_posix()) for path in files):
        message = "Not a complete portable ZIP."
        raise ValueError(message)
    return files
