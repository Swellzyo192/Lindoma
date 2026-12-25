"""UI components for Lindoma."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.ui.main_window import MainWindow
    from lindoma.ui.queue_panel import QueuePanel
    from lindoma.ui.voice_picker import VoicePicker

__all__ = ["MainWindow", "QueuePanel", "VoicePicker"]

_MODULES = {"MainWindow": "main_window", "QueuePanel": "queue_panel", "VoicePicker": "voice_picker"}


def __getattr__(name: str) -> object:
    """Load a widget on first use, so that importing one module does not import all."""
    module = _MODULES.get(name)
    if module is None:
        message = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(message)
    return getattr(import_module(f"{__name__}.{module}"), name)
