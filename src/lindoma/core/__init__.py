"""Lindoma core application."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from lindoma.core.app import main
    from lindoma.core.server import APIServer


def __getattr__(name: str) -> type[APIServer] | Callable[[], NoReturn]:
    """Load entry points on demand without creating a core/TTS import cycle."""
    if name == "APIServer":
        from lindoma.core.server import APIServer

        return APIServer
    if name == "main":
        from lindoma.core.app import main
        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["main", "APIServer"]
