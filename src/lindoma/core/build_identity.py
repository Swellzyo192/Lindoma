"""Small nonsecret build identifier for troubleshooting different portable ZIPs."""
import json
import re
import stat
from pathlib import Path
from typing import Protocol
from lindoma.user_paths import current


class BuildProfile(Protocol):
    @property
    def portable(self) -> bool: ...

    @property
    def root(self) -> Path: ...


def portable_build_id(paths: BuildProfile | None = None) -> str | None:
    paths = paths or current()
    if not paths.portable:
        return None
    path = paths.root / "BUILD_INFO.json"
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_size > 8192
                or getattr(info, "st_file_attributes", 0) & 0x400):
            return None
        with path.open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) > 8192:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        version, source = data.get("version"), data.get("source_sha256")
        if (not isinstance(version, str) or not re.fullmatch(r"[0-9][0-9A-Za-z.+-]{0,31}", version)
                or not isinstance(source, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", source)):
            return None
    except (OSError, ValueError, RecursionError):
        return None
    return f"Lindoma {version} · {source[:12].lower()}"
