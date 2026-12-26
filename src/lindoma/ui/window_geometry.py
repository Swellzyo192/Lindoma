"""Initial sizes are Qt logical pixels, bounded to the owner's current work area."""

from __future__ import annotations

from PyQt6.QtWidgets import QWidget

from PyQt6.QtWidgets import QApplication


def fit_initial(window: QWidget, width: int, height: int) -> None:
    owner = window.parentWidget()
    screen = owner.screen() if owner is not None else window.screen()
    if screen is None:
        screen = QApplication.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        # Leave space for the non-client frame and taskbar. Do not divide by DPR:
        # Qt already reports the work area in device-independent units.
        width = min(width, max(1, available.width() - 24))
        height = min(height, max(1, available.height() - 56))
    window.resize(width, height)
