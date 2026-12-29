"""Names and filesystem entries safe to reproduce in a Windows portable tree."""

from __future__ import annotations

import ntpath
import stat
import unicodedata
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import os
    from collections.abc import Callable


def _legacy_windows_reserved(name: str) -> bool:
    return PureWindowsPath(name).is_reserved()


_windows_reserved: Callable[[str], bool] = getattr(ntpath, "isreserved", _legacy_windows_reserved)


def name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def check_name(name: str) -> None:
    forbidden = '<>:"/\\|?*'
    if (
        not name
        or name.endswith((" ", "."))
        or "~" in name
        or any(c in forbidden or c < " " for c in name)
        or _windows_reserved(name)
        or name.partition(".")[0].upper() in {"CONIN$", "CONOUT$"}
    ):
        message = "Unsupported Windows filename; no installation changed."
        raise ValueError(message)


def checked_entry(path: Path) -> os.stat_result:
    absolute = path.absolute()
    for item in (*reversed(absolute.parents), absolute):
        if item.name:
            check_name(item.name)
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            message = "Links and reparse points are not supported."
            raise ValueError(message)
    result = absolute.lstat()
    if not (
        stat.S_ISDIR(result.st_mode) or (stat.S_ISREG(result.st_mode) and result.st_nlink == 1)
    ):
        message = "Expected a directory or regular, single-link file."
        raise ValueError(message)
    return result
