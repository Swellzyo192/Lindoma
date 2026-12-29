"""Separate editor for Russian pronunciation of English words and phrases."""

from __future__ import annotations

from PyQt6.QtWidgets import QPlainTextEdit, QPushButton

from lindoma.core import english_aliases
from lindoma.ui.cards import Card, caption, label
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state

_ERRORS = {
    english_aliases.INVALID_KEY: (
        "Слева нужны английские слова или короткая фраза, не адрес и не шаблон.",
        "Enter English words or a short phrase, not an address or a pattern.",
    ),
    english_aliases.INVALID_VALUE: (
        "Справа нужно русское произношение; «+» допустим перед ударной гласной.",
        "Use Cyrillic pronunciation on the right; “+” can mark a stressed vowel.",
    ),
    english_aliases.DUPLICATE: ("Такая запись уже есть.", "This exact entry already exists."),
    english_aliases.FORMAT: ("Нужна запись «слово = произношение».", "Use “word = pronunciation”."),
    english_aliases.TOO_MANY: ("Слишком много записей.", "Too many entries."),
    english_aliases.TOO_LONG: ("Словарь слишком длинный.", "The dictionary is too long."),
    english_aliases.CHANGED: (
        "Словарь изменился. Скопируйте правки и откройте настройки заново.",
        "The dictionary changed. Copy your edits and reopen Settings.",
    ),
}


class EnglishAliasesSection(Card):
    def __init__(self) -> None:
        super().__init__(tr("Эксперимент тестового чата", "Test Chat experiment"))
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("good game = гуд гейм\nAlex = алекс")
        self.words.setMinimumHeight(110)
        self.save_button = QPushButton(tr("Сохранить произношения", "Save pronunciations"))
        self.save_button.clicked.connect(self.save)
        self.status = label("", "muted")
        self._saved: dict[str, str] | None = None
        self._saved_text = ""
        help_text = tr(
            "Только для английского режима в тестовом чате и голосов Silero v5.6 RU. "
            "Свои записи важнее встроенных. Сначала самая длинная фраза, затем точный регистр. "
            "До {0} записей, по одной на строке: английская фраза = русское произношение. "
            "Чтобы удалить запись, уберите строку.",
            "Test Chat's English mode with Silero v5.6 RU only. "
            "Your entries override the defaults. "
            "Longest phrases first, exact case preferred. Up to {0} entries, one per line: "
            "English phrase = Cyrillic pronunciation. Delete a line to remove it.",
        ).format(english_aliases.MAX_ENTRIES)
        self.body.addWidget(label(help_text, "muted"))
        self.body.addWidget(
            caption(tr("Свой словарь произношений", "Custom pronunciation dictionary"), self.words)
        )
        self.body.addWidget(self.words)
        self.body.addWidget(self.save_button)
        self.body.addWidget(self.status)
        self._load()

    def _show(self, text: str, role: str) -> None:
        self.status.setText(text)
        set_style_state(self.status, "role", role)

    def _load(self) -> None:
        try:
            self._saved = english_aliases.load_dictionary()
        except (OSError, english_aliases.AliasError):
            self.words.setReadOnly(True)
            self.save_button.setEnabled(False)
            self._show(
                tr(
                    "Не удалось прочитать словарь. Проверьте настройки.",
                    "Could not read the dictionary. Check the settings file.",
                ),
                "error",
            )
        else:
            self._saved_text = "\n".join(f"{key} = {spoken}" for key, spoken in self._saved.items())
            self.words.setPlainText(self._saved_text)

    def has_unsaved_changes(self) -> bool:
        if self._saved is None:
            return False
        text = self.words.toPlainText()
        if text == self._saved_text:
            return False
        try:
            return english_aliases.parse_dictionary(text) != self._saved
        except english_aliases.AliasError:
            return True

    def discard_changes(self) -> None:
        if self._saved is None:
            return
        self.words.setPlainText(self._saved_text)
        self._show("", "muted")

    def save(self) -> bool:
        if self._saved is None:
            return False
        try:
            entries = english_aliases.parse_dictionary(self.words.toPlainText())
            english_aliases.save_dictionary(entries, previous=self._saved)
        except english_aliases.AliasError as exc:
            location = tr("Строка {0}: ", "Line {0}: ").format(exc.line) if exc.line else ""
            self._show(location + tr(*_ERRORS[exc.code]), "error")
            return False
        except OSError:
            self._show(
                tr("Не удалось сохранить словарь.", "Could not save the dictionary."), "error"
            )
            return False
        else:
            self._saved = entries
            self._saved_text = self.words.toPlainText()
            self._show(tr("Сохранено.", "Saved."), "success")
            return True
