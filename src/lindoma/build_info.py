"""Which commit the running portable build was made from."""

from __future__ import annotations

import json
from pathlib import Path

BUILD_INFO = Path(__file__).parents[2] / "BUILD_INFO.json"


def build_commit() -> str | None:
    """Short commit; None in an installation from source or a build made without git."""
    try:
        info: dict[str, str | None] = json.loads(BUILD_INFO.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    commit = info["commit"]
    return commit[:12] if commit else None
