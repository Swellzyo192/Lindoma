"""Construct optional tab contents exactly once, on access or selection."""
from PyQt6.QtWidgets import QTabWidget, QVBoxLayout, QWidget


class LazyPage(QWidget):
    def __init__(self, factory):
        super().__init__()
        self._factory = factory
        self.content = None
        QVBoxLayout(self).setContentsMargins(0, 0, 0, 0)

    def ensure_built(self):
        if self.content is None:
            self.content = self._factory()
            self.layout().addWidget(self.content)
        return self.content


class LazyTabs(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self._ensure_current)

    def add_lazy(self, factory, title):
        page = LazyPage(factory)
        self.addTab(page, title)
        return page

    def _ensure_current(self, index):
        page = self.widget(index)
        if isinstance(page, LazyPage):
            page.ensure_built()

    def currentWidget(self):
        page = super().currentWidget()
        return page.ensure_built() if isinstance(page, LazyPage) else page

    def setCurrentWidget(self, widget):
        index = self.indexOf(widget)
        if index >= 0:
            self.setCurrentIndex(index)

    def indexOf(self, widget):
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
