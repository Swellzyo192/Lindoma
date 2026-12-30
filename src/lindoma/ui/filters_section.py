"""The settings section with the chat filters."""

from __future__ import annotations

from dataclasses import replace

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.filter_presets import PRESETS
from lindoma.core.message_filters import (
    LINK_REPLACEMENT,
    MAX_FILTER_SECONDS,
    MAX_REPLACEMENT_LENGTH,
    MAX_SWEAR_WORD_LENGTH,
    MAX_SWEAR_WORDS,
    SWEAR_REPLACEMENT,
    FilterSettings,
    FilterSettingsError,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.ui.cards import Card, caption, label, name_widget
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state

FILTER_TITLES: dict[str, tuple[str, str]] = {
    "cooldown": ("Пауза на зрителя, с", "Pause per viewer, s"),
    "age": ("Пропускать старше, с", "Skip older than, s"),
    "stream_length": ("Символов в сообщении", "Characters per message"),
    "test_length": ("Символов в тест-чате", "Characters in the test chat"),
    "links": ("Ссылки", "Links"),
    "words": ("Запрещённые слова", "Blocked words"),
    "word_action": ("При совпадении", "On a match"),
    "phrase": ("Фраза замены", "Replacement phrase"),
    "announce_author": ("Имя при смене автора", "Name on author change"),
}


def _preset_title(platform: str, name: str) -> str:
    return f"{'YouTube' if platform == 'youtube' else 'Twitch'}: {name.lower()}"


FILTER_TITLES.update(
    {
        f"settings-preset-{preset.id}": (
            _preset_title(preset.platform, preset.label_ru),
            _preset_title(preset.platform, preset.label_en),
        )
        for preset in PRESETS
    }
)


_WORDS_HEIGHT = 110


def _seconds(value: float, zero: str) -> QDoubleSpinBox:
    editor = QDoubleSpinBox()
    editor.setDecimals(1)
    editor.setRange(0, MAX_FILTER_SECONDS)
    editor.setSpecialValueText(zero)
    editor.setValue(value)
    return editor


def _action(replacement: str, selected: str) -> QComboBox:
    editor = QComboBox()
    editor.addItem(tr("Пропускать сообщение", "Skip the message"), "skip")
    editor.addItem(replacement, "replace")
    editor.setCurrentIndex(editor.findData(selected))
    return editor


def _length(value: int) -> QSpinBox:
    editor = QSpinBox()
    editor.setRange(1, MAX_TEXT_LIMIT)
    editor.setValue(value)
    return editor


def _saved_filters() -> tuple[FilterSettings, str]:
    """Return the saved filters, or the defaults with the reason why they are shown."""
    try:
        return load_filter_settings(), ""
    except OSError as exc:
        return FilterSettings(), error_text(exc)


def _invalid_text(field: str) -> str:
    """Explain the values that the editors of the section let through."""
    if field == "swear_words":
        text = tr(
            "Не сохранено: не больше {0} строк, в каждой до {1} символов.",
            "Not saved: at most {0} lines of up to {1} characters.",
        )
        return text.format(MAX_SWEAR_WORDS, MAX_SWEAR_WORD_LENGTH)
    return tr(
        "Не сохранено: фраза замены пуста или сама содержит запрещённое слово.",
        "Not saved: the replacement phrase is empty or has a blocked word in it.",
    )


class FiltersSection(QWidget):
    """Edits the filters of the profile; a running session keeps the ones it started with."""

    def __init__(self) -> None:
        super().__init__()
        saved, problem = _saved_filters()
        self.cooldown = _seconds(saved.cooldown_seconds, tr("выключено", "off"))
        self.age = _seconds(saved.max_message_age_s, tr("без ограничения", "no limit"))
        self.stream_length = _length(saved.stream_text_limit)
        self.test_length = _length(saved.test_text_limit)
        links = tr("Заменять на «{0}»", "Replace with “{0}”").format(LINK_REPLACEMENT)
        self.links = _action(links, saved.link_mode)
        self.words = QPlainTextEdit("\n".join(saved.swear_words))
        self.words.setMaximumHeight(_WORDS_HEIGHT)
        self.words.setPlaceholderText(tr("По одному слову на строке", "One word per line"))
        self.word_action = _action(tr("Заменять фразой", "Replace with a phrase"), saved.swear_mode)
        self.phrase = QLineEdit(saved.swear_replacement)
        self.phrase.setMaxLength(MAX_REPLACEMENT_LENGTH)
        self.phrase.setPlaceholderText(tr("слово скрыто", "word hidden"))
        self.word_action.currentIndexChanged.connect(self._sync_phrase)
        self._sync_phrase()
        self.save_button = QPushButton(tr("Сохранить фильтры", "Save filters"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        # The defaults on the screen must not replace rules that could not be read.
        self.save_button.setEnabled(not problem)
        note = tr(
            "Действуют со следующего запуска озвучки.", "Applied on the next start of speech."
        )
        self.status = label(problem or note, "error" if problem else "muted")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        rows: tuple[tuple[str, QWidget], ...] = (
            (tr(*FILTER_TITLES["cooldown"]), self.cooldown),
            (tr(*FILTER_TITLES["age"]), self.age),
            (tr(*FILTER_TITLES["stream_length"]), self.stream_length),
            (tr(*FILTER_TITLES["test_length"]), self.test_length),
            (tr(*FILTER_TITLES["links"]), self.links),
            (tr(*FILTER_TITLES["words"]), self.words),
            (tr(*FILTER_TITLES["word_action"]), self.word_action),
            (tr(*FILTER_TITLES["phrase"]), self.phrase),
        )
        for text, editor in rows:
            form.addRow(caption(text, editor), editor)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._author_card(enabled=saved.announce_author))
        layout.addWidget(self._preset_card(saved.preset_ids))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()

    def _author_card(self, *, enabled: bool) -> Card:
        card = Card(tr("Автор сообщения", "Message author"))
        self.announce_author = QCheckBox(tr(*FILTER_TITLES["announce_author"]))
        self.announce_author.setChecked(enabled)
        card.body.addWidget(self.announce_author)
        card.body.addWidget(
            label(
                tr(
                    "Только для озвучки чата. При выборе облачного голоса имя зрителя "
                    "передаётся этому движку вместе с сообщением.",
                    "Live chat only. With a cloud voice selected, the viewer name "
                    "is sent to that engine along with the message.",
                ),
                "muted",
            )
        )
        return card

    def _preset_card(self, enabled: list[str]) -> Card:
        card = Card(tr("Готовые наборы слов", "Word presets"))
        note = tr(
            "Русские и английские слова, собранные для Lindoma. Меняют только озвучку, "
            "сообщения в чате остаются.",
            "Russian and English words collected for Lindoma. They change the speech only, "
            "the messages stay in the chat.",
        )
        card.body.addWidget(label(note, "muted"))
        self.presets: dict[str, QCheckBox] = {}
        for preset in PRESETS:
            key = f"settings-preset-{preset.id}"
            box = QCheckBox(tr(*FILTER_TITLES[key]))
            name_widget(box, key)
            box.setChecked(preset.id in enabled)
            self.presets[preset.id] = box
            card.body.addWidget(box)
        return card

    def _sync_phrase(self) -> None:
        self.phrase.setEnabled(self.word_action.currentData() == "replace")

    def _edited(self) -> FilterSettings:
        words = (line.strip() for line in self.words.toPlainText().splitlines())
        phrase = self.phrase.text().strip()
        if not phrase and not self.phrase.isEnabled():
            phrase = SWEAR_REPLACEMENT
        return replace(
            load_filter_settings(),
            cooldown_seconds=self.cooldown.value(),
            max_message_age_s=self.age.value(),
            stream_text_limit=self.stream_length.value(),
            test_text_limit=self.test_length.value(),
            announce_author=self.announce_author.isChecked(),
            link_mode=str(self.links.currentData()),
            swear_words=[word for word in words if word],
            swear_mode=str(self.word_action.currentData()),
            swear_replacement=phrase,
            preset_ids=[preset_id for preset_id, box in self.presets.items() if box.isChecked()],
        )

    def save(self) -> None:
        role = "error"
        try:
            save_filter_settings(self._edited())
        except FilterSettingsError as exc:
            text = _invalid_text(exc.field)
        except OSError:
            text = tr(
                "Не удалось сохранить фильтры. Проверьте файл настроек.",
                "Could not save the filters. Check the settings file.",
            )
        else:
            role = "success"
            text = tr(
                "Сохранено. Действуют со следующего запуска озвучки.",
                "Saved. Applied on the next start of speech.",
            )
        set_style_state(self.status, "role", role)
        self.status.setText(text)
