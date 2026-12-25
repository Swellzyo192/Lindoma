"""A combo box that filters voices by several languages at once."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import QPoint, QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)
from typing_extensions import override

from lindoma.ui.i18n import tr
from lindoma.ui.languages import language_code, language_label, language_options

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from PyQt6.QtGui import QKeyEvent, QWheelEvent

# Edge voices that detect Russian and English by themselves; other "Multilingual" voices do not:
# https://learn.microsoft.com/azure/ai-services/speech-service/speech-synthesis-markup-voice
_BILINGUAL_VOICES = frozenset(
    f"en-US-{name}MultilingualNeural" for name in ("Andrew", "Ava", "Brian", "Emma")
)
BILINGUAL = "bilingual"
_SEARCH_FROM = 10
_LIST_HEIGHT = 320
_OPEN_KEYS = (
    Qt.Key.Key_Space,
    Qt.Key.Key_Return,
    Qt.Key.Key_Enter,
    Qt.Key.Key_Down,
    Qt.Key.Key_Up,
    Qt.Key.Key_F4,
)


def is_bilingual(voice_id: str) -> bool:
    return voice_id in _BILINGUAL_VOICES


def accepts(selected: frozenset[str], language: str, voice_id: str) -> bool:
    """Tell whether a voice passes the filter; an empty selection accepts all."""
    return (
        not selected
        or language_code(language) in selected
        or (BILINGUAL in selected and is_bilingual(voice_id))
    )


def _name(key: str) -> str:
    return (
        tr("Русский + английский", "Russian + English") if key == BILINGUAL else language_label(key)
    )


class _Popup(QMenu):
    """Check boxes in a menu that stays open while they are toggled."""

    def __init__(
        self,
        owner: QWidget,
        keys: list[str],
        selected: frozenset[str],
        choose: Callable[[Iterable[str]], None],
    ) -> None:
        super().__init__(owner)
        self._choose = choose
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Поиск языка", "Find a language"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._narrow)
        layout.addWidget(self.search)
        self.search.setVisible(len(keys) > _SEARCH_FROM)
        rows = QWidget()
        stack = QVBoxLayout(rows)
        self.boxes: dict[str, QCheckBox] = {}
        for key in keys:
            box = self.boxes[key] = QCheckBox(_name(key))
            box.setChecked(key in selected)
            box.toggled.connect(self._changed)
            stack.addWidget(box)
        stack.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(rows)
        scroll.setFixedHeight(min(_LIST_HEIGHT, rows.sizeHint().height() + 8))
        scroll.setMinimumWidth(rows.sizeHint().width() + 36)
        layout.addWidget(scroll)
        layout.addLayout(self._buttons())
        action = QWidgetAction(self)
        action.setDefaultWidget(panel)
        self.addAction(action)

    def _buttons(self) -> QHBoxLayout:
        reset = QPushButton(tr("Все языки", "All languages"))
        reset.clicked.connect(self._reset)
        done = QPushButton(tr("Готово", "Done"))
        done.setProperty("role", "accent")
        done.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addWidget(reset)
        row.addWidget(done)
        return row

    def _changed(self) -> None:
        self._choose(key for key, box in self.boxes.items() if box.isChecked())

    def _reset(self) -> None:
        for box in self.boxes.values():
            box.setChecked(False)
        self.search.clear()

    def _narrow(self, text: str) -> None:
        wanted = text.strip().casefold()
        for key, box in self.boxes.items():
            box.setVisible(wanted in f"{key} {box.text()}".casefold())


class LanguageFilter(QComboBox):
    """Shows the selected languages; its popup selects several of them."""

    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.selected: frozenset[str] = frozenset()
        self._keys: list[str] = []
        self._popup: _Popup | None = None
        self.addItem(tr("Все языки", "All languages"))
        self.currentIndexChanged.connect(self._pick_one)

    def set_options(self, voices: Iterable[tuple[str, str]]) -> None:
        """Offer the languages of (voice id, language tag) pairs and keep the selection."""
        pairs = list(voices)
        codes = {code for _voice_id, tag in pairs if (code := language_code(tag))}
        keys = [code for _name, code in language_options(codes)]
        if any(is_bilingual(voice_id) for voice_id, _tag in pairs):
            keys.insert(min(2, len(keys)), BILINGUAL)
        if keys == self._keys:
            return
        self._close_popup()
        self._keys = keys
        with QSignalBlocker(self):
            while self.count() > 1:
                self.removeItem(1)
            for key in keys:
                self.addItem(_name(key), key)
        self.select(self.selected.intersection(keys))

    def select(self, keys: Iterable[str]) -> None:
        """Select the languages; none means all of them."""
        selected = frozenset(keys)
        names = [_name(key) for key in self._keys if key in selected]
        several = len(names) > 1
        summary = tr("Языков: {0}", "Languages: {0}").format(len(names))
        with QSignalBlocker(self):
            self.setItemText(0, summary if several else tr("Все языки", "All languages"))
            self.setCurrentIndex(self.findData(next(iter(selected))) if len(names) == 1 else 0)
        self.setToolTip(", ".join(names))
        self.setAccessibleDescription(", ".join(names))
        if selected != self.selected:
            self.selected = selected
            self.changed.emit()

    def _pick_one(self, index: int) -> None:
        self.select([str(self.itemData(index))] if index > 0 else [])

    @override
    def showPopup(self) -> None:
        if self._popup is not None or not self._keys:
            return
        popup = self._popup = _Popup(self, self._keys, self.selected, self.select)
        popup.aboutToHide.connect(self._forget_popup)
        popup.popup(self.mapToGlobal(QPoint(0, self.height())))
        target = popup.search if len(self._keys) > _SEARCH_FROM else popup.boxes[self._keys[0]]
        target.setFocus()

    @override
    def hidePopup(self) -> None:
        self._close_popup()
        super().hidePopup()

    def _close_popup(self) -> None:
        if self._popup is not None:
            self._popup.close()

    def _forget_popup(self) -> None:
        popup, self._popup = self._popup, None
        if popup is not None:
            popup.deleteLater()

    @override
    def wheelEvent(self, e: QWheelEvent | None) -> None:
        """Leave the wheel to the page: scrolling it must not change the filter."""
        if e is not None:
            e.ignore()

    @override
    def keyPressEvent(self, e: QKeyEvent | None) -> None:
        if e is not None and e.key() in _OPEN_KEYS:
            self.showPopup()
        else:
            super().keyPressEvent(e)
