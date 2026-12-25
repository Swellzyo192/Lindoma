"""Shared, atomic JSON settings transactions for the desktop process."""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()


def read_settings(path: Path | str) -> dict[str, Any]:
    """Read a complete settings snapshot, defaulting on malformed data."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class SettingsFormatError(OSError):
    """Existing profile is not editable JSON. Keep its original bytes intact."""


def _read_for_update(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as stream:
            if not os.fstat(stream.fileno()).st_mode & 0o222:
                raise PermissionError("Файл настроек доступен только для чтения.")
            raw = stream.read()
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        raise SettingsFormatError("Файл настроек повреждён; оригинал сохранён.") from exc
    if not isinstance(data, dict):
        raise SettingsFormatError("Неверный формат файла настроек; оригинал сохранён.")
    return data


@contextmanager
def _writer_lock(target: Path):
    # Stable sidecar: replacing target changes its inode, so never lock the
    # target itself or unlink the lock file. Closing fd releases the OS lock.
    fd = os.open(
        target.with_name(target.name + ".lock"),
        os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Unusable settings lock")
        if os.name == "nt":
            import msvcrt

            def acquire():
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            if info.st_uid != os.getuid() or info.st_nlink != 1:
                raise OSError("Unusable settings lock")

            def acquire():
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        deadline = time.monotonic() + 0.4
        while True:
            try:
                acquire()
                break
            except OSError as err:
                if err.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("Файл настроек занят. Повторите сохранение.") from None
                time.sleep(0.01)
        yield
    finally:
        os.close(fd)


def update_settings(path: Path | str, update: Callable[[dict[str, Any]], None]) -> None:
    """Serialize a read/modify/write transaction and publish with os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(target.name + ".lock")
    failed = False
    try:
        with _LOCK, _writer_lock(target):
            data = _read_for_update(target)
            update(data)
            encoded = json.dumps(data, indent=2, ensure_ascii=False)
            temporary: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=target.parent,
                    prefix=f".{target.name}.",
                    suffix=".part",
                    delete=False,
                ) as stream:
                    temporary = Path(stream.name)
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
            except BaseException:
                failed = True
                raise
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
    finally:
        if failed:
            # The transaction aborted: drop the sidecar so a failed write does
            # not leave stray lock files in the profile directory. The fd is
            # already closed by the context manager, so the unlink is safe.
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass
