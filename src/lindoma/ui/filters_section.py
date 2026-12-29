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
from lindoma.ui.cards import Card, caption, label
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.settings_search import search_terms
from lindoma.ui.style_state import set_style_state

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
        self._search_terms()
        self.save_button = QPushButton(tr("Сохранить фильтры", "Save filters"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        # The defaults on the screen must not replace rules that could not be read.
        self.save_button.setEnabled(not problem)
        self._saved: FilterSettings | None = None
        note = tr(
            "Действуют со следующего запуска озвучки.", "Applied on the next start of speech."
        )
        self._default_note = note
        self.status = label(problem or note, "error" if problem else "muted")
        layout = QVBoxLayout(self)
        layout.addLayout(self._build_form())
        layout.addWidget(self._preset_card(saved.preset_ids))
        layout.addWidget(self._mask_card(saved))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()
        if not problem:
            self._saved = self._draft()

    def _build_form(self) -> QFormLayout:
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        rows: tuple[tuple[str, QWidget], ...] = (
            (tr("Пауза на зрителя, с", "Pause per viewer, s"), self.cooldown),
            (tr("Пропускать старше, с", "Skip older than, s"), self.age),
            (tr("Символов в сообщении", "Characters per message"), self.stream_length),
            (tr("Символов в тест-чате", "Characters in the test chat"), self.test_length),
            (tr("Ссылки", "Links"), self.links),
            (tr("Запрещённые слова", "Blocked words"), self.words),
            (tr("При совпадении", "On a match"), self.word_action),
            (tr("Фраза замены", "Replacement phrase"), self.phrase),
        )
        for text, editor in rows:
            form.addRow(caption(text, editor), editor)
        return form

    def _search_terms(self) -> None:
        search_terms(self.cooldown, "пауза на зрителя задержка антиспам cooldown viewer delay")
        search_terms(self.age, "возраст сообщения время жизни TTL message age expiry timeout")
        search_terms(
            self.stream_length, "лимит символов трансляции live stream character message length"
        )
        search_terms(self.test_length, "лимит символов тестового чата test chat character limit")
        search_terms(self.links, "ссылки почта email URL web links")
        search_terms(self.words, "запрещённые слова мат blacklist blocked words profanity")
        search_terms(self.word_action, "действие при совпадении block word action moderation")
        search_terms(self.phrase, "фраза замены replacement phrase")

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
            platform = "YouTube" if preset.platform == "youtube" else "Twitch"
            box = QCheckBox(f"{platform}: {tr(preset.label_ru, preset.label_en).lower()}")
            box.setChecked(preset.id in enabled)
            self.presets[preset.id] = box
            card.body.addWidget(box)
        return card

    def _mask_card(self, saved: FilterSettings) -> Card:
        card = Card(tr("Обход фильтра", "Word disguises"))
        self.disguised = QCheckBox(tr("Замаскированные слова", "Match disguised words"))
        self.extended = QCheckBox(tr("Разделители, цифры, повторы", "Separators, digits, repeats"))
        self.strict = QCheckBox(tr("Слова в другом алфавите", "Words in another script"))
        for box, checked in (
            (self.disguised, saved.match_disguised_words),
            (self.extended, saved.match_extended_disguises),
            (self.strict, saved.match_whole_script_disguises),
        ):
            box.setChecked(checked)
            card.body.addWidget(box)
        card.body.addWidget(
            label(
                tr(
                    "Для целых слов от четырёх букв. Слова целиком в другом алфавите "
                    "могут давать ложные совпадения.",
                    "Whole words of 4+ letters. Matching entire words in another script "
                    "may produce false positives.",
                ),
                "muted",
            )
        )
        self.disguised.toggled.connect(self._sync_masks)
        self._sync_masks()
        return card

    def _sync_masks(self) -> None:
        for box in (self.extended, self.strict):
            box.setEnabled(self.disguised.isChecked())
            if not self.disguised.isChecked():
                box.setChecked(False)

    def _sync_phrase(self) -> None:
        self.phrase.setEnabled(self.word_action.currentData() == "replace")

    def _draft(self, base: FilterSettings | None = None) -> FilterSettings:
        words = (line.strip() for line in self.words.toPlainText().splitlines())
        phrase = self.phrase.text().strip()
        if not phrase and not self.phrase.isEnabled():
            phrase = SWEAR_REPLACEMENT
        return replace(
            base or FilterSettings(),
            cooldown_seconds=self.cooldown.value(),
            max_message_age_s=self.age.value(),
            stream_text_limit=self.stream_length.value(),
            test_text_limit=self.test_length.value(),
            link_mode=str(self.links.currentData()),
            swear_words=[word for word in words if word],
            swear_mode=str(self.word_action.currentData()),
            swear_replacement=phrase,
            preset_ids=[preset_id for preset_id, box in self.presets.items() if box.isChecked()],
            match_disguised_words=self.disguised.isChecked(),
            match_extended_disguises=self.extended.isChecked(),
            match_whole_script_disguises=self.strict.isChecked(),
        )

    def _edited(self) -> FilterSettings:
        return self._draft(load_filter_settings())

    def has_unsaved_changes(self) -> bool:
        return self._saved is not None and self._draft() != self._saved

    def discard_changes(self) -> None:
        if self._saved is None:
            return
        saved = self._saved
        self.cooldown.setValue(saved.cooldown_seconds)
        self.age.setValue(saved.max_message_age_s)
        self.stream_length.setValue(saved.stream_text_limit)
        self.test_length.setValue(saved.test_text_limit)
        self.links.setCurrentIndex(self.links.findData(saved.link_mode))
        self.words.setPlainText("\n".join(saved.swear_words))
        self.word_action.setCurrentIndex(self.word_action.findData(saved.swear_mode))
        self.phrase.setText(saved.swear_replacement)
        self._sync_phrase()
        for preset_id, box in self.presets.items():
            box.setChecked(preset_id in saved.preset_ids)
        self.disguised.setChecked(saved.match_disguised_words)
        self.extended.setChecked(saved.match_extended_disguises)
        self.strict.setChecked(saved.match_whole_script_disguises)
        self._sync_masks()
        set_style_state(self.status, "role", "muted")
        self.status.setText(self._default_note)

    def save(self) -> bool:
        role = "error"
        ok = False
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
            self._saved = self._draft()
            ok = True
            role = "success"
            text = tr(
                "Сохранено. Действуют со следующего запуска озвучки.",
                "Saved. Applied on the next start of speech.",
            )
        set_style_state(self.status, "role", role)
        self.status.setText(text)
        return ok
