"""Build a verified candidate without updating or launching the existing installation."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import string
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import ZipFile

from lindoma.portable.upgrade_paths import check_name, checked_entry, name_key
from lindoma.portable.upgrade_profile import plan_profile, verify_profile
from lindoma.portable.upgrade_zip import archive_files

if TYPE_CHECKING:
    from collections.abc import Generator
    from io import BufferedReader
    from zipfile import ZipInfo

_MARGIN = 64 * 1024**2
_BLOCK = 1024**2


def _require_space(parent: Path, amount: int) -> None:
    if shutil.disk_usage(parent).free < amount + _MARGIN:
        message = "Not enough free space for an independent verified copy."
        raise OSError(message)


def _validate_inputs(old: Path, archive: Path, destination: Path, sha256: str) -> None:
    if len(sha256) != hashlib.sha256().digest_size * 2 or any(
        c not in string.hexdigits for c in sha256
    ):
        message = "Supply the independently published SHA-256 for the release ZIP."
        raise ValueError(message)
    if any(
        p.anchor.startswith(("//", "\\\\")) or ".." in p.parts for p in (old, archive, destination)
    ):
        message = "Use local paths without parent traversal."
        raise ValueError(message)
    if old.parent != destination.parent or archive.is_relative_to(old):
        message = "Choose a new sibling destination and keep the ZIP outside the old installation."
        raise ValueError(message)
    check_name(destination.name)
    if os.path.lexists(destination):
        message = "The destination already exists."
        raise FileExistsError(message)
    if not stat.S_ISREG(checked_entry(old / "lindoma.bat").st_mode):
        message = "Old installation lacks a regular lindoma.bat."
        raise ValueError(message)


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


@contextmanager
def _input(path: Path) -> Generator[BufferedReader, None, None]:
    info = checked_entry(path)
    if not stat.S_ISREG(info.st_mode):
        message = "Expected a regular input file."
        raise ValueError(message)
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            message = "Input file changed before copying."
            raise ValueError(message)
        yield stream
        after = checked_entry(path)
        if not os.path.samestat(after, info) or (after.st_size, after.st_mtime_ns) != (
            info.st_size,
            info.st_mtime_ns,
        ):
            message = "Source changed during copying. Close Lindoma and try again."
            raise ValueError(message)


def _snapshot(source: Path, path: Path, expected: str) -> None:
    _require_space(path.parent, checked_entry(source).st_size)
    with _input(source) as inp, path.open("xb") as out:
        shutil.copyfileobj(inp, out, _BLOCK)
    if _digest(path).hex() != expected.lower():
        message = "ZIP SHA-256 does not match the published digest."
        raise ValueError(message)


def _write_member(archive: ZipFile, info: ZipInfo, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with archive.open(info) as inp, output.open("xb") as out:
        while block := inp.read(_BLOCK):
            digest.update(block)
            out.write(block)
    if output.stat().st_size != info.file_size or _digest(output) != digest.digest():
        message = "Extracted file failed its size or digest check."
        raise ValueError(message)


def _copy_profile(source: Path, output: Path) -> None:
    if stat.S_ISDIR(checked_entry(source).st_mode):
        output.mkdir(parents=True, exist_ok=True)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    with _input(source) as inp:
        with output.open("xb") as out:
            shutil.copyfileobj(inp, out, _BLOCK)
        inp.seek(0)
        if hashlib.file_digest(inp, "sha256").digest() != _digest(output):
            message = "Profile file failed its digest check."
            raise ValueError(message)


def _stage(old: Path, snapshot: Path, candidate: Path) -> None:
    profile = plan_profile(old)
    with ZipFile(snapshot) as archive:
        members = archive_files(archive)
        size = sum(item.file_size for item in members.values())
        _require_space(
            candidate.parent, size + sum(checked_entry(old / p).st_size for p in profile)
        )
        candidate.mkdir()
        for path, member in members.items():
            # A release may ship a seed catalogue; an existing local catalogue has priority.
            if path != Path("models/manifest.json") or path not in profile:
                _write_member(archive, member, candidate / path)
    keys: set[str] = set()
    for path in profile:
        key = name_key(path.as_posix())
        if key in keys:
            message = "Ambiguous Windows profile paths."
            raise ValueError(message)
        keys.add(key)
        _copy_profile(old / path, candidate / path)
    verify_profile(candidate)


def prepare_candidate(old: Path, archive: Path, sha256: str, destination: Path) -> Path:
    """Publish only a fully staged child of a freshly reserved sibling directory."""
    old, archive, destination = old.absolute(), archive.absolute(), destination.absolute()
    _validate_inputs(old, archive, destination, sha256)
    with tempfile.TemporaryDirectory(
        prefix=".lindoma-upgrade-", dir=old.parent, ignore_cleanup_errors=True
    ) as temporary:
        staging = Path(temporary)
        snapshot = staging / "release.zip"
        candidate = staging / "Lindoma-Portable"
        _snapshot(archive, snapshot, sha256)
        _stage(old, snapshot, candidate)
        snapshot.unlink()
        with ExitStack() as rollback:
            destination.mkdir(mode=0o700)
            rollback.callback(destination.rmdir)
            result = candidate.rename(destination / candidate.name)
            rollback.pop_all()
    return result
