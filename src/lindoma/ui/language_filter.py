"""Language facets shared by the stream, voice library and catalog."""

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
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

from lindoma.ui.i18n import tr
from lindoma.ui.languages import language_label

# Microsoft Speech, "Adjust speaking languages". Only exact Edge IDs with
# advertised Russian and English auto-detection, not every 'Multilingual' ID.
# https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice
UNIVERSAL = frozenset(
    "en-US-" + name + "MultilingualNeural" for name in ("Andrew", "Ava", "Brian", "Emma")
)
PRIORITY = ("en", "ru", "universal")


def code(value):
    return str(value or "").strip().lower().replace("_", "-").split("-")[0]


def universal(voice_id, engine):
    return getattr(engine, "value", engine) == "edge" and voice_id in UNIVERSAL


def accepts(selected, language, voice_id, engine):
    return (
        not selected
        or code(language) in selected
        or ("universal" in selected and universal(voice_id, engine))
    )


def label(key):
    return {"en": "ENG", "universal": "Universal"}.get(key, key.upper())


class LanguageFilter(QComboBox):
    """The popup stays open while checking items. Empty selection means all."""

    changed = pyqtSignal()

    def __init__(self, all_label=None):
        super().__init__()
        self.all_label = all_label or tr("Все языки", "All languages")
        self.selected = frozenset()
        self.keys = []
        self._menu = None
        self.currentIndexChanged.connect(self._single)
        self.set_options([])

    def set_options(self, languages, bilingual=False):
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
            self.addItem(language_label(k), k)
        self._set(self.selected.intersection(keys))
        self.blockSignals(old)

    def findData(self, data, *args):
        return super().findData(code(data) if isinstance(data, str) else data, *args)

    def _single(self, idx):
        self._set([self.itemData(idx)] if idx > 0 else [])

    def reset_languages(self):
        self._set([])

    def _set(self, values):
        selected = frozenset(values)
        changed = selected != self.selected
        self.selected = selected
        tags = [label(k) for k in self.keys if k in selected]
        full = ", ".join(tags) or self.all_label
        short = (
            full
            if len(tags) <= 2 and len(full) <= 12
            else tr("Языков: ", "Languages: ") + str(len(tags))
        )
        old = self.blockSignals(True)
        self.setItemText(0, short if len(tags) > 1 else self.all_label)
        super().setCurrentIndex(self.findData(next(iter(selected))) if len(tags) == 1 else 0)
        self.blockSignals(old)
        self.setToolTip(full)
        self.setAccessibleDescription(full)
        if changed:
            self.changed.emit()

    def showPopup(self):
        if self._menu or not self.keys:
            return
        menu = self._menu = QMenu(self)
        menu.aboutToHide.connect(self._closed)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        # A visible parentless editor becomes a transient top-level window.
        search = QLineEdit(panel)
        search.setPlaceholderText(tr("Поиск языка", "Find language"))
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
        for key in self.keys:
            text = {
                "en": tr("ENG · Английский", "ENG · English"),
                "ru": tr("RU · Русский", "RU · Russian"),
                "universal": "Universal · ENG + RU",
            }.get(key, label(key))
            box = boxes[key] = QCheckBox(text)
            box.setChecked(key in self.selected)
            box.toggled.connect(lambda _: self._set(k for k, b in boxes.items() if b.isChecked()))
            stack.addWidget(box)
        stack.addStretch()
        scroll.setWidget(rows)
        height = min(320, max(80, rows.sizeHint().height() + 8))
        scroll.setFixedHeight(height)
        scroll.setMinimumWidth(max(224, rows.sizeHint().width() + 35))
        layout.addWidget(scroll)

        def narrow(value):
            for key, box in boxes.items():
                box.setVisible(value.strip().casefold() in (key + " " + box.text()).casefold())

        search.textChanged.connect(narrow)
        buttons = QHBoxLayout()
        reset = QPushButton(tr("Все языки", "All languages"))
        done = QPushButton(tr("Готово", "Done"))
        done.setProperty("role", "accent")

        def clear():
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
        menu.popup(self.mapToGlobal(QPoint(0, self.height())))
        (search if len(self.keys) > 10 else next(iter(boxes.values()), done)).setFocus()

    def _closed(self):
        menu, self._menu = self._menu, None
        super().hidePopup()
        if menu:
            menu.deleteLater()

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Down,
            Qt.Key.Key_Up,
            Qt.Key.Key_F4,
        ):
            self.showPopup()
        else:
            super().keyPressEvent(event)
