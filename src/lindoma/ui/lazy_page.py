"""A page that is built when it is first shown."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QFrame, QScrollArea, QWidget
from typing_extensions import override

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtGui import QShowEvent


class LazyPage(QScrollArea):
    """Scrolls its content, so the page's minimum size does not limit the window."""

    def __init__(self, build: Callable[[], QWidget]) -> None:
        super().__init__()
        self._build = build
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)

    def ensure_built(self) -> None:
        if self.widget() is None:
            self.setWidget(self._build())

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        self.ensure_built()
        super().showEvent(a0)
