"""Reevaluate a dynamic Qt stylesheet property without rebuilding a widget."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget


def set_style_state(widget: QWidget, key: str, value: object) -> None:
    if widget.property(key) != value:
        widget.setProperty(key, value)
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()
