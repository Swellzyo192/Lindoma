"""Lightweight shared exceptions; never import a synthesis backend to display an error."""


class KokoroModelNotReady(FileNotFoundError):
    """Explicit installation is required before requesting synthesis."""
