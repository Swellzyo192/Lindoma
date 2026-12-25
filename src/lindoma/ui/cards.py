"""Titled cards and captions shared by the pages and settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget


def name_widget(widget: QWidget, name: str) -> None:
    """Set the object name used by the stylesheet and the tests."""
    widget.setProperty("objectName", name)


def label(text: str, role: str) -> QLabel:
    """Create a wrapping label with a role of the stylesheet."""
    result = QLabel(text)
    result.setWordWrap(True)
    result.setProperty("role", role)
    return result


def caption(text: str, control: QWidget) -> QLabel:
    """Create a muted label that also names its control for screen readers."""
    result = label(text, "muted")
    result.setBuddy(control)
    control.setAccessibleName(text)
    return result


class Card(QFrame):
    """A framed group of controls under a heading."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(12, 10, 12, 12)
        self.body.setSpacing(6)
        self.body.addWidget(label(title, "heading"))
