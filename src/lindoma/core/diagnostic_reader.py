"""Read bounded tails from ordinary log files, without following file links."""

from __future__ import annotations

import os
import stat
from collections import deque
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

TAIL_BYTES = 512 * 1024
LINES_PER_FILE = 4096
RECORD_BYTES = 64 * 1024


@dataclass(frozen=True)
class LogTail:
    lines: Iterable[bytes]
    identity: tuple[int, int]
    trimmed: bool
    partial: bool


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _check_ordinary(path: Path) -> os.stat_result:
    parent = path.parent.lstat()
    info = path.lstat()
    if not stat.S_ISDIR(parent.st_mode) or _reparse(parent):
        message = "unsafe log directory"
        raise OSError(message)
    if not stat.S_ISREG(info.st_mode) or _reparse(info) or info.st_nlink > 1:
        message = "unsafe log file"
        raise OSError(message)
    return info


def _read_bytes(path: Path, info: os.stat_result, byte_limit: int) -> tuple[bytes, int, bool]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    try:
        with os.fdopen(fd, "rb", closefd=False) as stream:
            opened = os.fstat(fd)
            if (
                not stat.S_ISREG(opened.st_mode)
                or _reparse(opened)
                or not os.path.samestat(info, opened)
            ):
                message = "log changed while opening"
                raise OSError(message)
            offset = max(0, opened.st_size - byte_limit)
            if offset:
                stream.seek(offset - 1)
                starts_mid_line = stream.read(1) != b"\n"
            else:
                starts_mid_line = False
            expected = opened.st_size - offset
            data = stream.read(expected)
            partial = len(data) != expected
            if starts_mid_line:
                data = data.partition(b"\n")[2]
            return data, offset, partial
    finally:
        os.close(fd)


def read_tail(
    path: Path,
    *,
    complete_lines: bool,
    byte_limit: int = TAIL_BYTES,
    line_limit: int | None = LINES_PER_FILE,
) -> LogTail:
    info = _check_ordinary(path)
    data, offset, partial = _read_bytes(path, info, byte_limit)
    if complete_lines and data and not data.endswith(b"\n"):
        data = data[: data.rfind(b"\n") + 1]
        partial = True
    lines = (row.removesuffix(b"\n") for row in BytesIO(data))
    identity = (info.st_dev, info.st_ino)
    if line_limit is None:
        return LogTail(lines, identity, bool(offset), partial)
    recent = deque(lines, maxlen=line_limit + 1)
    trimmed = len(recent) > line_limit
    if trimmed:
        recent.popleft()
    return LogTail(recent, identity, bool(offset) or trimmed, partial)
