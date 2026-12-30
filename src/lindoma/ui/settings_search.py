"""Local bilingual settings index; only the selected real page is constructed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import QLineEdit, QListWidget, QWidget
from typing_extensions import override

from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from lindoma.ui.settings_dialog import Section


_SEPARATORS = str.maketrans("-—,:&", "     ")


def _normalized(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").translate(_SEPARATORS).split())


def _matches(words: list[str], text: str) -> bool:
    terms = _normalized(text).split()
    return all(any(term.startswith(word) for term in terms) for word in words)


@dataclass(frozen=True)
class SearchTarget:
    section: int
    control: str
    ru: str
    en: str
    aliases: str = ""

    def rank(self, query: str, section: tuple[str, str]) -> int | None:
        titles = (_normalized(self.ru), _normalized(self.en))
        if query in titles:
            return 0
        words = query.split()
        if _matches(words, f"{self.ru} {self.en}"):
            return 1
        if _matches(words, f"{self.ru} {self.en} {self.aliases} {' '.join(section)}"):
            return 2
        return None

    def resolve(self, widget: QWidget) -> QWidget | None:
        if not self.control:
            return widget
        # The existing page owns its editors; local action buttons have object names.
        control: object = getattr(widget, self.control, None)
        if isinstance(control, QWidget):
            return control
        return widget.findChild(QWidget, self.control)


_ALIASES = {
    (0, "mode"): "светлая темная night dark light",
    (0, "accent"): "палитра palette colour",
    (0, "language"): "локализация localization",
    (1, "twitch_button"): "вход войти аккаунт авторизация sign in login oauth account",
    (1, "youtube_button"): "youtube ютуб ссылка канал link channel video",
    (2, "cooldown"): "задержка кулдаун антиспам cooldown",
    (2, "age"): "возраст срок ttl expiry",
    (2, "stream_length"): "лимит длина трансляция limit length stream",
    (2, "test_length"): "лимит длина limit length",
    (2, "links"): "почта email url",
    (2, "words"): "фильтр мат blacklist moderation",
    (2, "word_action"): "пропуск замена skip replace filter",
    (2, "phrase"): "при замене текст replacement",
    (
        3,
        "settings-audio-output",
    ): "громкость устройство наушники динамики volume sound device headphones",
    (3, "hotkey-skip"): "горячая клавиша hotkey global shortcut",
    (3, "hotkey-pause"): "горячая клавиша hotkey global shortcut",
    (4, "words"): "ударение ударений stress",
    (5, "enabled"): "эффект voice",
    (5, "port"): "rvc",
    (5, "models"): "rvc",
    (5, "find_button"): "rvc",
    (6, "pause"): "задержка интервал delay interval",
    (6, "size_limit"): "лимит размер capacity size",
    (6, "prepare_ahead"): "предзагрузка prefetch",
    (7, "save_button"): "журнал логи экспорт logs diagnostics export",
    (8, ""): "версия сборка о программе version build about",
}


class SettingsSearch(QObject):
    def __init__(
        self,
        parent: QWidget,
        sections: tuple[Section, ...],
        visit: Callable[[SearchTarget], None],
        set_page: Callable[[int], None],
    ) -> None:
        super().__init__(parent)
        self._sections = sections
        self._visit = visit
        self._set_page = set_page
        self._matches: list[SearchTarget] = []
        self.field = QLineEdit()
        title = tr("Поиск по настройкам", "Search settings")
        self.field.setPlaceholderText(title)
        self.field.setAccessibleName(title)
        self.field.setMaxLength(128)
        self.field.setClearButtonEnabled(True)
        self._find = QShortcut(QKeySequence.StandardKey.Find, parent)
        self._find.activated.connect(self.field.setFocus)
        self.results = QListWidget()
        self.results.setAccessibleName(tr("Результаты поиска", "Search results"))
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setWordWrap(True)
        self.field.installEventFilter(self)
        self.results.installEventFilter(self)
        self.field.textChanged.connect(self._query)
        self.results.itemClicked.connect(self._activate)

    def targets(self) -> Iterator[SearchTarget]:
        for row, section in enumerate(self._sections):
            for control, (ru, en) in section.titles.items():
                aliases = _ALIASES.get((row, control), "")
                if control.startswith("settings-preset-"):
                    aliases = "набор фильтр preset moderation"
                yield SearchTarget(row, control, ru.replace("&", ""), en.replace("&", ""), aliases)

    def _query(self, query: str) -> None:
        query = _normalized(query)
        self.results.clear()
        ranked = [
            (rank, target)
            for target in self.targets()
            if query
            and (rank := target.rank(query, self._sections[target.section].names)) is not None
        ]
        self._matches = [target for _rank, target in sorted(ranked, key=lambda pair: pair[0])]
        self._set_page(1 if query else 0)
        for target in self._matches:
            path = tr(*self._sections[target.section].names)
            self.results.addItem(f"{tr(target.ru, target.en)}\n{path}")
        if self._matches:
            self.results.setCurrentRow(0)
        elif query:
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
