"""Reevaluate a dynamic Qt stylesheet property without rebuilding a widget."""

from __future__ import annotations


def set_style_state(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()
