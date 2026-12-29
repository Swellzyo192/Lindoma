"""The settings section with the user's word stress."""

from __future__ import annotations

from PyQt6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from lindoma.core import stress
from lindoma.ui.author_settings import AuthorSettings
from lindoma.ui.cards import caption, label
from lindoma.ui.english_aliases_section import EnglishAliasesSection
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.mention_settings import MentionSection
from lindoma.ui.settings_search import search_terms
from lindoma.ui.style_state import set_style_state

_PROBLEMS = {
    stress.FORMAT: (
        "нужна запись «слово = сл+ово».",
        "write it as “слово = сл+ово”.",
    ),
    stress.NOT_A_WORD: (
        "слева нужно слово до {0} букв, справа — произношение кириллицей.",
        "use one word of up to {0} letters and a Cyrillic pronunciation.",
    ),
    stress.NO_MARK: (
        "справа нужен один «+» перед ударной гласной.",
        "the right side needs one “+” before the stressed vowel.",
    ),
    stress.OTHER_WORD: (
        "слева и справа разные слова.",
        "the two sides are different words.",
    ),
    stress.DUPLICATE: ("это слово уже есть выше.", "this word is already above."),
    stress.TOO_MANY: ("в словаре не больше {1} слов.", "the dictionary holds at most {1} words."),
    stress.TOO_LONG: ("словарь слишком длинный.", "the dictionary is too long."),
}


def _problem_text(error: stress.StressDictionaryError) -> str:
    place = tr("Не сохранено. ", "Not saved. ")
    if error.line is not None:
        place += tr("Строка {0}: ", "Line {0}: ").format(error.line)
    reason = tr(*_PROBLEMS[error.code]).format(stress.MAX_WORD_LENGTH, stress.MAX_ENTRIES)
    return place + reason


class PronunciationSection(QWidget):
    """Edits the stress dictionary; the next message already uses it."""

    def __init__(self) -> None:
        super().__init__()
        self.words = QPlainTextEdit()
        search_terms(
            self.words,
            "словарь ударений английские слова произношение "
            "English words stress dictionary pronunciation",
        )
        self.words.setPlaceholderText("творог = твор+ог\nraid = рэйд")
        self.save_button = QPushButton(tr("Сохранить словарь", "Save the dictionary"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        self.status = label("", "muted")
        self._saved_words: dict[str, str] | None = None
        self._saved_text = ""
        self._load_words()
        purpose = tr(
            "Ударения и английские слова задаются здесь: по одной записи на строке, "
            "«+» перед ударной гласной. Другие формы слова нужны отдельной строкой.",
            "One word and its pronunciation per line. Put “+” before "
            "the stressed vowel. Other forms of a word need their own lines.",
        )
        voices = tr(
            "Ударения работают с русскими голосами Silero, Piper и Kokoro RU, но не с Edge. "
            "Ударение, поставленное в самом сообщении («прив+ет»), важнее словаря.",
            "Russian stress works in Silero, Piper and Kokoro RU, but not Edge. "
            "A mark in the message itself (“прив+ет”) overrides the dictionary.",
        )
        english = tr(
            "Для Silero v5.6 RU можно вписать английское слово и его произношение: raid = рэйд. "
            "Одна запись работает и в эфире, и в тестовом чате.",
            "For Silero v5.6 RU, enter an English word and its pronunciation: raid = рэйд. "
            "The same entry applies on stream and in Test Chat.",
        )
        layout = QVBoxLayout(self)
        self.author = AuthorSettings()
        layout.addWidget(self.author)
        layout.addWidget(label(purpose, "muted"))
        layout.addWidget(label(english, "muted"))
        layout.addWidget(
            caption(tr("Словарь произношения", "Pronunciation dictionary"), self.words)
        )
        layout.addWidget(self.words, 1)
        layout.addWidget(label(voices, "muted"))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        self.mentions = MentionSection()
        layout.addWidget(self.mentions)
        self.english_aliases = EnglishAliasesSection()
        layout.addWidget(self.english_aliases)

    def _load_words(self) -> None:
        try:
            saved = stress.load_dictionary(strict=True)
        except OSError as exc:
            self.words.setReadOnly(True)
            self.save_button.setEnabled(False)
            self._show(error_text(exc), "error")
        else:
            self._saved_words = saved
            self._saved_text = "\n".join(f"{word} = {saved[word]}" for word in saved)
            self.words.setPlainText(self._saved_text)

    def _stress_dirty(self) -> bool:
        if self._saved_words is None:
            return False
        text = self.words.toPlainText()
        if text == self._saved_text:
            return False
        try:
            return stress.parse_dictionary(text) != self._saved_words
        except stress.StressDictionaryError:
            return True

    def has_unsaved_changes(self) -> bool:
        return self._stress_dirty() or any(
            editor.has_unsaved_changes()
            for editor in (self.author, self.mentions, self.english_aliases)
        )

    def save_changes(self) -> bool:
        editors = (
            (self.author.has_unsaved_changes, self.author.save),
            (self._stress_dirty, self.save),
            (self.mentions.has_unsaved_changes, self.mentions.save),
            (self.english_aliases.has_unsaved_changes, self.english_aliases.save),
        )
        ok = True
        for is_dirty, save_editor in editors:
            if is_dirty() and not save_editor():
                ok = False
        return ok

    def discard_changes(self) -> None:
        if self._saved_words is not None:
            self.words.setPlainText(self._saved_text)
            self._show("", "muted")
        self.author.discard_changes()
        self.mentions.discard_changes()
        self.english_aliases.discard_changes()

    def _show(self, text: str, role: str) -> None:
        set_style_state(self.status, "role", role)
        self.status.setText(text)

    def save(self) -> bool:
        if self._saved_words is None:
            return False
        try:
            words = stress.parse_dictionary(self.words.toPlainText())
            stress.save_dictionary(words, previous=self._saved_words)
        except stress.StressDictionaryError as exc:
            self._show(_problem_text(exc), "error")
            return False
        except stress.StressDictionaryChangedError:
            text = tr(
                "Словарь изменился. Скопируйте свои правки и откройте настройки заново.",
                "The dictionary changed. Copy your edits and reopen Settings.",
            )
            self._show(text, "error")
            return False
        except OSError:
            text = tr(
                "Не удалось сохранить. Проверьте файл настроек.",
                "Could not save. Check the settings file.",
            )
            self._show(text, "error")
            return False
        else:
            self._saved_words = words
            self._saved_text = self.words.toPlainText()
            text = tr(
                "Сохранено. Действует со следующего сообщения.",
                "Saved. Applied from the next message.",
            )
            self._show(text, "success")
            return True
