"""Construct optional tab contents exactly once, on access or selection."""

from __future__ import annotations

from collections.abc import Callable
from typing import Generic, TypeVar

from PyQt6.QtWidgets import QTabWidget, QVBoxLayout, QWidget


_W = TypeVar("_W", bound=QWidget)


class LazyPage(QWidget, Generic[_W]):
    def __init__(self, factory: Callable[[], _W]) -> None:
        super().__init__()
        self._factory = factory
        self.content: _W | None = None
        QVBoxLayout(self).setContentsMargins(0, 0, 0, 0)

    def ensure_built(self) -> _W:
        if self.content is None:
            self.content = self._factory()
            self.layout().addWidget(self.content)
        return self.content


class LazyTabs(QTabWidget):
    def __init__(self, parent: QWidget | None=None) -> None:
        super().__init__(parent)
        self.currentChanged.connect(self._ensure_current)

    def add_lazy(self, factory: Callable[[], _W], title: str) -> LazyPage[_W]:
        page = LazyPage(factory)
        self.addTab(page, title)
        return page

    def _ensure_current(self, index: int) -> None:
        page = self.widget(index)
        if isinstance(page, LazyPage):
            page.ensure_built()

    def currentWidget(self) -> QWidget | None:
        page = super().currentWidget()
        return page.ensure_built() if isinstance(page, LazyPage) else page

    def setCurrentWidget(self, widget: QWidget | None) -> None:
        index = self.indexOf(widget)
        if index >= 0:
            self.setCurrentIndex(index)

    def indexOf(self, widget: QWidget | None) -> int:
        if widget is None:
            return -1
        index = super().indexOf(widget)
        if index >= 0:
            return index
        for row in range(self.count()):
            page = self.widget(row)
            if isinstance(page, LazyPage) and page.content is widget:
                return row
        return -1
