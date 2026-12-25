"""Initial window sizes that fit the screen."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QApplication

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget

# Room for the window frame and its title bar.
FRAME_WIDTH = 24
FRAME_HEIGHT = 56


def fit_initial(window: QWidget, width: int, height: int) -> None:
    """Resize the window, but not beyond the work area of its owner's screen."""
    owner = window.parentWidget() or window
    screen = owner.screen() or QApplication.primaryScreen()
    if screen is not None:
        area = screen.availableGeometry()
        width = min(width, max(1, area.width() - FRAME_WIDTH))
        height = min(height, max(1, area.height() - FRAME_HEIGHT))
    window.resize(width, height)
