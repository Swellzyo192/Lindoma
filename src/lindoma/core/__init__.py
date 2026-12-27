"""Lindoma core application."""


def __getattr__(name):
    """Load entry points on demand without creating a core/TTS import cycle."""
    if name == "APIServer":
        from lindoma.core.server import APIServer

        return APIServer
    if name == "main":
        from lindoma.core.app import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["APIServer", "main"]
