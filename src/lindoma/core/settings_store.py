"""Shared, atomic JSON settings transactions for the desktop process."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Callable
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


def update_settings(path: Path | str, update: Callable[[dict[str, Any]], None]) -> None:
    """Serialize a read/modify/write transaction and publish with os.replace."""
    target = Path(path)
    with _LOCK:
        data = read_settings(target)
        update(data)
        encoded = json.dumps(data, indent=2, ensure_ascii=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent,
                prefix=f".{target.name}.", suffix=".part", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
