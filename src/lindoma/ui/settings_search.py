"""Find visible setting names, never the values entered in their editors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import QAbstractButton, QLabel, QLineEdit, QListWidget, QWidget
from typing_extensions import override

from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


_SEARCH_TERMS = "settingsSearchTerms"


def search_terms(control: QWidget, terms: str) -> None:
    """Attach optional bilingual synonyms to a real searchable control."""
    control.setProperty(_SEARCH_TERMS, terms)


@dataclass(frozen=True)
class SearchTarget:
    group: int
    path: str
    name: str
    control: QWidget

    def matches(self, words: list[str]) -> bool:
        aliases: object = self.control.property(_SEARCH_TERMS)
        extra = aliases if isinstance(aliases, str) else ""
        terms = f"{self.name} {self.path} {extra}".casefold().replace("ё", "е")
        return all(word in terms for word in words)


def _controls(section: QWidget) -> Iterator[tuple[str, QWidget]]:
    for caption in section.findChildren(QLabel):
        control = caption.buddy()
        if (
            control is not None
            and caption.window() is section.window()
            and control.isVisibleTo(section)
        ):
            yield caption.text().replace("&", ""), control
    for button in section.findChildren(QAbstractButton):
        if button.text() and button.window() is section.window() and button.isVisibleTo(section):
            yield button.text().replace("&", ""), button


def section_targets(row: int, group: str, section: str, widget: QWidget) -> Iterator[SearchTarget]:
    yield SearchTarget(row, group, section, widget)
    path = group if group == section else f"{group} › {section}"
    for title, control in _controls(widget):
        yield SearchTarget(row, path, title, control)


class SettingsSearch(QObject):
    def __init__(
        self,
        parent: QWidget,
        targets: Callable[[], Iterator[SearchTarget]],
        visit: Callable[[SearchTarget], None],
        set_page: Callable[[int], None],
    ) -> None:
        super().__init__(parent)
        self._targets = targets
        self._visit = visit
        self._set_page = set_page
        self._matches: list[SearchTarget] = []
        self.field = QLineEdit()
        title = tr("Поиск по настройкам", "Search settings")
        self.field.setPlaceholderText(title)
        self.field.setAccessibleName(title)
        self.field.setClearButtonEnabled(True)
        self._find = QShortcut(QKeySequence.StandardKey.Find, parent)
        self._find.activated.connect(self.field.setFocus)
        self.results = QListWidget()
        self.results.setAccessibleName(tr("Результаты поиска", "Search results"))
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.field.installEventFilter(self)
        self.results.installEventFilter(self)
        self.field.textChanged.connect(self._query)
        self.results.itemClicked.connect(self._activate)

    def _query(self, query: str) -> None:
        words = query.casefold().replace("ё", "е").split()
        self.results.clear()
        self._matches = [t for t in self._targets() if t.matches(words)] if words else []
        self._set_page(1 if words else 0)
        for target in self._matches:
            self.results.addItem(f"{target.name}\n{target.path}")
        if self._matches:
            self.results.setCurrentRow(0)
        elif words:
            self.results.addItem(tr("Ничего не найдено", "No settings found"))
            item = self.results.item(0)
            if item is not None:
                item.setFlags(Qt.ItemFlag.NoItemFlags)

    def _activate(self) -> None:
        row = self.results.currentRow()
        if 0 <= row < len(self._matches):
            target = self._matches[row]
            self.field.clear()
            self._visit(target)

    @override
    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if (
            not isinstance(event, QKeyEvent)
            or event.type() != QEvent.Type.KeyPress
            or not self.field.text()
        ):
            return False
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.field.clear()
            self.field.setFocus()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._activate()
        elif key == Qt.Key.Key_Down and watched is self.field and self._matches:
            self.results.setFocus()
        else:
            return False
        return True
