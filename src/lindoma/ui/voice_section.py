"""The session card that chooses a voice and tunes its volume and rate."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
)

from lindoma.core.runtime import CURATED_VOICES, DEFAULT_VOICE, SimpleModeController, VoiceOption
from lindoma.ui.cards import Card, caption, label, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.language_filter import LanguageFilter, accepts
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.speed_control import rate_text, speed_row

if TYPE_CHECKING:
    from collections.abc import Iterator

_ID = Qt.ItemDataRole.UserRole
_ENGINE = Qt.ItemDataRole.UserRole + 1
_LANGUAGE = Qt.ItemDataRole.UserRole + 2
_SPEED_STEP = 10


def _label_text(option: VoiceOption) -> str:
    """Translate the place in a label such as "Ирина (Piper, RU, локально)"."""
    return option.label.replace(", локально)", tr(", локально)", ", local)")).replace(
        ", облако)", tr(", облако)", ", cloud)")
    )


def _language(option: VoiceOption) -> str:
    """Read the language from the same label: it stands between the engine and the place."""
    details = option.label.rpartition("(")[2].split(", ")
    return "".join(details[1:-1])


class VoiceSection(Card):
    """Lists the voices of the controller; only the selection matters outside."""

    notice = pyqtSignal(str, str)
    catalog_requested = pyqtSignal()

    def __init__(self, controller: SimpleModeController) -> None:
        super().__init__(tr("Голос", "Voice"))
        self.controller = controller
        # A saved voice that is not listed yet: it may appear after a download.
        self.missing = ""
        # The list keeps showing the voice of a running session.
        self.locked = False
        self._known_tuning: dict[str, tuple[int, int]] = {}
        self._build_filters()
        self._build_list()
        self._build_tuning()

    # -- widgets -------------------------------------------------------------

    def _build_filters(self) -> None:
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("Имя голоса", "Voice name"))
        self.search.setAccessibleName(tr("Поиск голоса", "Find a voice"))
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._select_first_match)
        self.catalog_button = QPushButton(tr("Каталог", "Catalog"))
        self.catalog_button.setToolTip(
            tr("Найти, прослушать или установить голос", "Find, preview or install a voice")
        )
        self.catalog_button.clicked.connect(self.catalog_requested)
        self.engine_filter = QComboBox()
        self.engine_filter.setAccessibleName(tr("Движок", "Engine"))
        self.engine_filter.currentIndexChanged.connect(self._filter)
        self.language_filter = LanguageFilter()
        self.language_filter.setAccessibleName(tr("Язык", "Language"))
        self.language_filter.changed.connect(self._filter)
        self.reset_button = QPushButton(tr("Сброс", "Reset"))
        self.reset_button.clicked.connect(self.reset_filters)
        first, second = QHBoxLayout(), QHBoxLayout()
        first.addWidget(self.search, 1)
        first.addWidget(self.catalog_button)
        for box in (self.engine_filter, self.language_filter):
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            box.setMinimumContentsLength(7)
            second.addWidget(box, 1)
        second.addWidget(self.reset_button)
        self.body.addLayout(first)
        self.body.addLayout(second)

    def _build_list(self) -> None:
        self.list = QListWidget()
        name_widget(self.list, "voice_list")
        self.list.setAccessibleName(tr("Голос для озвучки чата", "Voice for the chat"))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(96)
        self.list.setMaximumHeight(160)
        self.list.currentRowChanged.connect(self._selection_changed)
        self.list.itemClicked.connect(self._forget_missing)
        self.body.addWidget(self.list)
        self.hint = plain(label("", "muted"))
        self.body.addWidget(self.hint)

    def _build_tuning(self) -> None:
        self.volume = QSlider(Qt.Orientation.Horizontal)
        name_widget(self.volume, "voice_volume")
        self.volume.setRange(0, 100)
        self.volume.setValue(100)
        self.volume_caption = caption(tr("Громкость голоса", "Voice volume"), self.volume)
        self.speed = QSlider(Qt.Orientation.Horizontal)
        name_widget(self.speed, "voice_speed")
        self.speed.setRange(50, 200)
        self.speed.setValue(100)
        self.speed_caption = caption(tr("Скорость речи", "Speech rate"), self.speed)
        self._show_tuning()
        self.volume.valueChanged.connect(self._tuning_changed)
        self.speed.valueChanged.connect(self._tuning_changed)
        self.body.addWidget(self.volume_caption)
        self.body.addWidget(self.volume)
        self.body.addWidget(self.speed_caption)
        self.body.addWidget(
            speed_row(
                self.speed,
                lambda: self.speed.setValue(self.speed.value() - _SPEED_STEP),
                lambda: self.speed.setValue(self.speed.value() + _SPEED_STEP),
            )
        )

    # -- voices --------------------------------------------------------------

    def _items(self) -> Iterator[QListWidgetItem]:
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item is not None:
                yield item

    def _find(self, voice_id: str) -> QListWidgetItem | None:
        return next((item for item in self._items() if item.data(_ID) == voice_id), None)

    def _options(self) -> list[VoiceOption]:
        try:
            found = cast("object", self.controller.list_voices())
        except (ImportError, OSError, ValueError):
            found = None
        listed = cast("list[object]", found) if isinstance(found, list) else []
        return [o for o in listed if isinstance(o, VoiceOption)] or list(CURATED_VOICES)

    def refresh(self) -> None:
        """Read the voices again and keep the selection, or restore the saved voice."""
        options = self._options()
        missing = "" if self.locked else self.missing
        wanted = missing or self.selected_id()
        with QSignalBlocker(self.list):
            self.list.clear()
            for option in options:
                self._add(option)
            found = self._find(wanted)
            if found is not None and missing:
                self.missing = ""
            self.list.setCurrentItem(found or self._find(DEFAULT_VOICE))
        self._fill_filters()
        self._filter()
        self.load_tuning()

    def _add(self, option: VoiceOption) -> None:
        item = QListWidgetItem(_label_text(option))
        item.setData(_ID, option.id)
        item.setData(_ENGINE, option.engine)
        item.setData(_LANGUAGE, _language(option))
        item.setToolTip(tooltip(option.id))
        self.list.addItem(item)

    def selected_id(self) -> str:
        item = self.list.currentItem()
        return str(item.data(_ID)) if item is not None else DEFAULT_VOICE

    def selected_name(self) -> str:
        item = self.list.currentItem()
        return item.text() if item is not None else self.selected_id()

    def saved_choice(self) -> str:
        """Return the voice to save, or nothing while a stand-in is selected."""
        return "" if self.missing or self.list.currentItem() is None else self.selected_id()

    def has(self, voice_id: str) -> bool:
        if self._find(voice_id) is None:
            self.refresh()
        return self._find(voice_id) is not None

    def select(self, voice_id: str) -> None:
        self.list.setCurrentItem(self._find(voice_id))
        self.missing = ""

    def recommended_id(self, engine: str) -> str:
        """Return a listed voice of the engine, preferring the usual Russian ones."""
        ids = [str(item.data(_ID)) for item in self._items() if item.data(_ENGINE) == engine]
        usual = [
            voice_id for voice_id in ids if voice_id in {DEFAULT_VOICE, "ru-RU-SvetlanaNeural"}
        ]
        return next(iter(usual or ids), "")

    def _forget_missing(self) -> None:
        self.missing = ""

    def _selection_changed(self) -> None:
        self._forget_missing()
        self._show_hint()
        self.load_tuning()

    def _show_hint(self) -> None:
        item = self.list.currentItem()
        if all(other.isHidden() for other in self._items()):
            text = tr(
                "Нет совпадений. Сбросьте фильтры или откройте каталог.",
                "No matches. Reset the filters or open the catalog.",
            )
        elif item is None:
            text = tr(
                "По умолчанию: Ирина (Piper). При первом запуске потребуется модель.",
                "Default: Irina (Piper). The first start needs its model.",
            )
        else:
            text = tr("Выбран: {0}", "Selected: {0}").format(item.text())
            if not item.isHidden():
                self.list.scrollToItem(item)
        self.hint.setText(text)

    # -- filters -------------------------------------------------------------

    def _fill_filters(self) -> None:
        engines = sorted({str(item.data(_ENGINE)) for item in self._items()})
        with QSignalBlocker(self.engine_filter):
            previous = self.engine_filter.currentData()
            self.engine_filter.clear()
            self.engine_filter.addItem(tr("Все движки", "All engines"))
            for engine in engines:
                self.engine_filter.addItem(engine.title(), engine)
            self.engine_filter.setCurrentIndex(max(0, self.engine_filter.findData(previous)))
        self.language_filter.set_options(
            (str(item.data(_ID)), str(item.data(_LANGUAGE))) for item in self._items()
        )

    def _filter(self) -> None:
        words = self.search.text().casefold().split()
        engine = self.engine_filter.currentData()
        languages = self.language_filter.selected
        for item in self._items():
            text = f"{item.text()} {item.data(_ID)}".casefold()
            visible = (
                (not engine or item.data(_ENGINE) == engine)
                and accepts(languages, str(item.data(_LANGUAGE)), str(item.data(_ID)))
                and all(word in text for word in words)
            )
            item.setHidden(not visible)
        self.reset_button.setEnabled(bool(words or engine or languages))
        self._show_hint()

    def _select_first_match(self) -> None:
        first = next((item for item in self._items() if not item.isHidden()), None)
        if first is not None:
            self.list.setCurrentItem(first)
            self.list.setFocus()

    def reset_filters(self) -> None:
        self.search.clear()
        self.engine_filter.setCurrentIndex(0)
        self.language_filter.select(())

    # -- tuning --------------------------------------------------------------

    def load_tuning(self) -> None:
        """Show the saved volume and rate of the selected voice."""
        voice_id = self.selected_id()
        try:
            tuning = self.controller.voice_tuning(voice_id)
        except (OSError, ValueError):
            volume, speed = self._known_tuning.get(voice_id, (100, 100))
        else:
            volume, speed = round(float(tuning.volume) * 100), round(float(tuning.speed) * 100)
            self._known_tuning[voice_id] = (volume, speed)
        with QSignalBlocker(self.volume), QSignalBlocker(self.speed):
            self.volume.setValue(volume)
            self.speed.setValue(speed)
        self._show_tuning()

    def _tuning_changed(self) -> None:
        self._show_tuning()
        voice_id = self.selected_id()
        volume, speed = self.volume.value(), self.speed.value()
        try:
            self.controller.set_voice_tuning(voice_id, volume / 100, speed / 100)
        except (OSError, ValueError):
            self.load_tuning()
            self.notice.emit(
                tr(
                    "Настройки голоса не сохранены. Показаны прежние значения.",
                    "The voice settings were not saved. The previous values are shown.",
                ),
                "error",
            )
        else:
            self._known_tuning[voice_id] = (volume, speed)

    def _show_tuning(self) -> None:
        volume, rate = self.volume.value(), rate_text(self.speed.value())
        self.volume_caption.setText(
            tr("Громкость голоса: {0}%", "Voice volume: {0}%").format(volume)
            if volume
            else tr("Громкость голоса: 0% · без звука", "Voice volume: 0% · muted")
        )
        self.speed_caption.setText(tr("Скорость речи: {0}", "Speech rate: {0}").format(rate))
