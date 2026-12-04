"""VoxForge core application."""

from voxforge.core.server import APIServer


def __getattr__(name):
    """Lazy import to avoid pulling in PyQt6 for tests that don't need it."""
    if name == "main":
        from voxforge.core.app import main
        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["main", "APIServer"]
