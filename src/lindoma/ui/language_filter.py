"""Language facets shared by the stream, voice library and catalog."""

from __future__ import annotations

from collections.abc import Iterable, Set
from PyQt6.QtGui import QMouseEvent, QKeyEvent, QWheelEvent

from PyQt6.QtCore import Qt, QPoint, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget, QWidgetAction)
from lindoma.ui.i18n import tr

# Microsoft Speech, "Adjust speaking languages". Only exact Edge IDs with
# advertised Russian and English auto-detection, not every 'Multilingual' ID.
# https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice
UNIVERSAL = frozenset("en-US-" + name + "MultilingualNeural"
                      for name in ("Andrew", "Ava", "Brian", "Emma"))
PRIORITY = ("en", "ru", "universal")


def code(value: object) -> str:
    return str(value or "").strip().lower().replace("_", "-").split("-")[0]


def universal(voice_id: str, engine: str) -> bool:
    return getattr(engine, "value", engine) == "edge" and voice_id in UNIVERSAL


def accepts(selected: Set[str], language: str, voice_id: str, engine: str) -> bool:
    return (not selected or code(language) in selected or
            ("universal" in selected and universal(voice_id, engine)))


def label(key: str) -> str:
    return {"en": "ENG", "universal": "RU + EN"}.get(key, key.upper())


class _LanguageMenu(QMenu):
    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        # A native Qt popup may receive the press instead of its owner.
        # Dismiss on the anchor, without replaying the click and reopening it.
        anchor = self.parentWidget()
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.rect().contains(event.position().toPoint())
                and anchor.rect().contains(anchor.mapFromGlobal(event.globalPosition().toPoint()))):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
            event.accept()
            self.close()
            return
        super().mousePressEvent(event)


class LanguageFilter(QComboBox):
    """The popup stays open while checking items. Empty selection means all."""
    changed = pyqtSignal()

    def __init__(self, all_label: str | None=None) -> None:
        super().__init__()
        self.all_label = all_label or tr("Все языки", "All languages")
        self.selected: frozenset[str] = frozenset()
        self.keys: list[str] = []
        self._menu: _LanguageMenu | None = None
        self.currentIndexChanged.connect(self._single)
        self.set_options([])

    def set_options(self, languages: Iterable[str], bilingual: bool=False) -> None:
        keys = {code(v) for v in languages if code(v)}
        if bilingual:
            keys.add("universal")
        ordered = [k for k in PRIORITY if k in keys] + sorted(keys.difference(PRIORITY))
        if self.keys == ordered and self.count():
            return
        if self._menu:
            self._menu.close()
        self.keys = ordered
        old = self.blockSignals(True)
        self.clear()
        self.addItem(self.all_label, None)
        for k in ordered:
            self.addItem(label(k), k)
        self._set(self.selected.intersection(keys))
        self.blockSignals(old)

    def findData(self, data: object, *args: int | Qt.MatchFlag) -> int:
        return super().findData(code(data) if isinstance(data, str) else data, *args)

    def _single(self, idx: int) -> None:
        self._set([self.itemData(idx)] if idx > 0 else [])

    def reset_languages(self) -> None:
        self._set([])

    def _set(self, values: Iterable[str]) -> None:
        selected = frozenset(values)
        changed = selected != self.selected
        self.selected = selected
        tags = [label(k) for k in self.keys if k in selected]
        full = ", ".join(tags) or self.all_label
        short = full if len(tags) <= 2 and len(full) <= 12 else tr("Языков: ", "Languages: ") + str(len(tags))
        old = self.blockSignals(True)
        self.setItemText(0, short if len(tags) > 1 else self.all_label)
        super().setCurrentIndex(self.findData(next(iter(selected))) if len(tags)==1 else 0)
        self.blockSignals(old)
        self.setToolTip(full)
        self.setAccessibleDescription(full)
        if changed:
            self.changed.emit()

    def showPopup(self) -> None:
        if self._menu or not self.keys:
            return
        menu = self._menu = _LanguageMenu(self)
        menu.aboutToHide.connect(self._closed)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        # A visible parentless editor becomes a transient top-level window.
        search = QLineEdit(panel)
        search_label = tr("Поиск языка", "Find language")
        search.setPlaceholderText(search_label)
        search.setAccessibleName(search_label)
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        if len(self.keys) <= 10:
            search.hide()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rows = QWidget()
        stack = QVBoxLayout(rows)
        stack.setContentsMargins(5, 4, 5, 4)
        stack.setSpacing(6)
        boxes = {}
        from lindoma.ui.languages import language_name
        for key in self.keys:
            text = (tr("Русский и английский · RU + EN", "Russian and English · RU + EN") if key == "universal" else
                    f"{label(key)} · {language_name(key)}")
            box = boxes[key] = QCheckBox(text)
            box.setChecked(key in self.selected)
            box.toggled.connect(lambda _: self._set(k for k,b in boxes.items() if b.isChecked()))
            stack.addWidget(box)
        no_matches = QLabel(tr("Язык не найден", "No matching languages"))
        no_matches.setObjectName("languageNoMatches")
        no_matches.setProperty("role", "muted")
        no_matches.hide()
        stack.addWidget(no_matches)
        stack.addStretch()
        scroll.setWidget(rows)
        height = min(320, max(80, rows.sizeHint().height()+8))
        scroll.setFixedHeight(height)
        scroll.setMinimumWidth(max(224, rows.sizeHint().width()+35))
        layout.addWidget(scroll)
        def narrow(value: str) -> None:
            query = value.strip().casefold()
            any_matches = False
            for key, box in boxes.items():
                matches = query in (key + " " + box.text()).casefold()
                box.setVisible(matches)
                any_matches |= matches
            no_matches.setVisible(not any_matches)
        search.textChanged.connect(narrow)
        buttons = QHBoxLayout()
        reset = QPushButton(tr("Все языки","All languages"))
        reset.setToolTip(tr("Снять отметки и показать все языки", "Clear selections and show all languages"))
        done = QPushButton(tr("Готово","Done"))
        done.setProperty("role","accent")
        def clear() -> None:
            for box in boxes.values():
                box.blockSignals(True)
                box.setChecked(False)
                box.blockSignals(False)
            search.clear()
            self.reset_languages()
        reset.clicked.connect(clear)
        done.clicked.connect(menu.close)
        buttons.addWidget(reset)
        buttons.addWidget(done)
        layout.addLayout(buttons)
        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addAction(action)
        # QMenu otherwise clamps a tall list against the screen edge and can
        # cover the field that opened it. Keep the field available to toggle.
        top = self.mapToGlobal(QPoint(0, 0))
        below = self.mapToGlobal(QPoint(0, self.height()))
        # Leave a small screen-edge inset: popup window frames can move a
        # menu at y=0 down by a few logical pixels, covering the anchor.
        screen = self.screen().availableGeometry().adjusted(0, 4, 0, -4)
        below_space = screen.bottom() + 1 - below.y()
        above_space = top.y() - screen.top()
        menu_height = menu.sizeHint().height()
        open_above = below_space < menu_height and above_space > below_space
        space = above_space if open_above else below_space
        if menu_height > space:
            scroll.setFixedHeight(max(1, height - (menu_height - space)))
            layout.activate()
            menu_height -= height - scroll.height()
        menu.popup(QPoint(top.x(), top.y() - menu_height) if open_above else below)
        (search if len(self.keys)>10 else next(iter(boxes.values()),done)).setFocus()

    def _closed(self) -> None:
        menu, self._menu = self._menu, None
        super().hidePopup()
        if menu:
            menu.deleteLater()

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        # Some platforms deliver the second click straight to the combo.
        if self._menu is not None and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self._menu.close()
            return
        super().mousePressEvent(event)

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        event.ignore()

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter,
                           Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_F4):
            self.showPopup()
        else:
            super().keyPressEvent(event)
