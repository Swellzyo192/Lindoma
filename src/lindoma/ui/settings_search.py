"""Local bilingual settings index; only the selected real page is constructed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import QLineEdit, QListWidget, QWidget
from typing_extensions import override

from lindoma.core.filter_presets import PRESETS
from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.core.filter_presets import FilterPreset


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


def _preset_target(preset: FilterPreset) -> SearchTarget:
    platform = "YouTube" if preset.platform == "youtube" else "Twitch"
    return SearchTarget(
        2,
        f"settings-preset-{preset.id}",
        f"{platform}: {preset.label_ru.lower()}",
        f"{platform}: {preset.label_en.lower()}",
        "набор фильтр preset moderation",
    )


# The section order is the existing SECTIONS in settings_dialog.py.
TARGETS = (
    SearchTarget(0, "mode", "Тема", "Theme", "светлая темная night dark light"),
    SearchTarget(0, "accent", "Цвет акцента", "Accent color", "палитра palette colour"),
    SearchTarget(
        0, "language", "Язык интерфейса", "Interface language", "локализация localization"
    ),
    SearchTarget(
        1,
        "twitch_button",
        "Вход в Twitch",
        "Twitch sign-in",
        "аккаунт авторизация login oauth account",
    ),
    SearchTarget(
        1, "youtube_button", "Эфир YouTube", "YouTube stream", "ссылка канал link channel video"
    ),
    SearchTarget(
        2,
        "cooldown",
        "Пауза на зрителя, с",
        "Pause per viewer, s",
        "задержка кулдаун антиспам cooldown",
    ),
    SearchTarget(2, "age", "Пропускать старше, с", "Skip older than, s", "возраст срок ttl expiry"),
    SearchTarget(
        2,
        "stream_length",
        "Символов в сообщении",
        "Characters per message",
        "лимит длина трансляция limit length stream",
    ),
    SearchTarget(
        2,
        "test_length",
        "Символов в тест-чате",
        "Characters in the test chat",
        "лимит длина limit length",
    ),
    SearchTarget(2, "links", "Ссылки", "Links", "почта email url"),
    SearchTarget(
        2, "words", "Запрещённые слова", "Blocked words", "фильтр мат blacklist moderation"
    ),
    SearchTarget(
        2, "word_action", "При совпадении", "On a match", "пропуск замена skip replace filter"
    ),
    SearchTarget(2, "phrase", "Фраза замены", "Replacement phrase", "при замене текст replacement"),
    *(_preset_target(preset) for preset in PRESETS),
    SearchTarget(
        3,
        "settings-audio-output",
        "Настроить вывод звука",
        "Set up the audio output",
        "громкость устройство наушники динамики volume sound device headphones",
    ),
    SearchTarget(
        4, "words", "Словарь ударений", "Stress dictionary", "ударение произношение pronunciation"
    ),
    SearchTarget(
        5, "enabled", "Менять голос через RVC", "Change the voice with RVC", "эффект voice"
    ),
    SearchTarget(5, "port", "Порт сервера", "Server port", "rvc"),
    SearchTarget(5, "models", "Модель", "Model", "rvc"),
    SearchTarget(5, "find_button", "Найти модели на сервере", "Find models on the server", "rvc"),
    SearchTarget(
        6,
        "pause",
        "Пауза между сообщениями, с",
        "Pause between messages, s",
        "задержка интервал delay interval",
    ),
    SearchTarget(
        6,
        "size_limit",
        "Сообщений в очереди",
        "Messages in the queue",
        "лимит размер capacity size",
    ),
    SearchTarget(
        6, "prepare_ahead", "Готовить речь заранее", "Prepare speech ahead", "предзагрузка prefetch"
    ),
    SearchTarget(
        7,
        "save_button",
        "Сохранить отчёт…",
        "Save a report…",
        "журнал логи экспорт logs diagnostics export",
    ),
    SearchTarget(8, "", "Версия и сборка", "Version and build", "о программе about"),
)


class SettingsSearch(QObject):
    def __init__(
        self,
        parent: QWidget,
        sections: tuple[tuple[str, str], ...],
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

    def _query(self, query: str) -> None:
        query = _normalized(query)
        self.results.clear()
        ranked = [
            (rank, target)
            for target in TARGETS
            if query and (rank := target.rank(query, self._sections[target.section])) is not None
        ]
        self._matches = [target for _rank, target in sorted(ranked, key=lambda pair: pair[0])]
        self._set_page(1 if query else 0)
        for target in self._matches:
            path = tr(*self._sections[target.section])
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
