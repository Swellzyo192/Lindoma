"""The settings section with the user's word stress."""

from __future__ import annotations

from PyQt6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from lindoma.core import stress
from lindoma.ui.cards import caption, label
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state

PRONUNCIATION_TITLES: dict[str, tuple[str, str]] = {
    "words": ("Словарь произношения", "Pronunciation dictionary"),
}


_PROBLEMS = {
    stress.FORMAT: (
        "нужна запись «слово = сл+ово».",
        "write it as “слово = сл+ово”.",
    ),
    stress.NOT_A_WORD: (
        "слева нужно одно русское или английское слово до {0} букв.",
        "the left side must be one Russian or English word of up to {0} letters.",
    ),
    stress.PRONUNCIATION: (
        "запишите произношение русскими буквами, например «raid = рэйд».",
        "write the pronunciation in Russian letters, for example “raid = рэйд”.",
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
}


def _problem_text(error: stress.StressDictionaryError) -> str:
    place = tr("Не сохранено. Строка {0}: ", "Not saved. Line {0}: ").format(error.line)
    reason = tr(*_PROBLEMS[error.code]).format(stress.MAX_WORD_LENGTH, stress.MAX_ENTRIES)
    return place + reason


class PronunciationSection(QWidget):
    """Edits the stress dictionary; the next message already uses it."""

    def __init__(self) -> None:
        super().__init__()
        self.words = QPlainTextEdit()
        self.words.setPlaceholderText("творог = твор+ог\nraid = рэйд")
        self.save_button = QPushButton(tr("Сохранить словарь", "Save the dictionary"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        self.status = label("", "muted")
        try:
            saved = stress.load_dictionary()
        except OSError as exc:
            # An empty editor must not replace words that could not be read.
            self.save_button.setEnabled(False)
            self._show(error_text(exc), "error")
        else:
            self.words.setPlainText("\n".join(f"{word} = {saved[word]}" for word in saved))
        purpose = tr(
            "Впишите слова, в которых голос ошибается с ударением: по одному на строке, "
            "«+» перед ударной гласной. Для русских голосов Silero v5.6 можно также задать "
            "чтение целого английского слова: «raid = рэйд».",
            "Add the words that the voice stresses wrongly: one per line, with “+” before "
            "the stressed vowel. For Silero v5.6 Russian voices you can also spell out an English "
            "word, for example “raid = рэйд”.",
        )
        voices = tr(
            "Ударения работают с русскими голосами Silero, Piper и Kokoro RU, но не с Edge. "
            "Ударение, поставленное в самом сообщении («прив+ет»), важнее словаря.",
            "Stress marks work with Russian Silero, Piper and Kokoro RU voices, but not Edge. "
            "A mark in the message itself (“прив+ет”) overrides the dictionary.",
        )
        layout = QVBoxLayout(self)
        layout.addWidget(label(purpose, "muted"))
        layout.addWidget(caption(tr(*PRONUNCIATION_TITLES["words"]), self.words))
        layout.addWidget(self.words, 1)
        layout.addWidget(label(voices, "muted"))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)

    def _show(self, text: str, role: str) -> None:
        set_style_state(self.status, "role", role)
        self.status.setText(text)

    def save(self) -> None:
        try:
            stress.save_dictionary(stress.parse_dictionary(self.words.toPlainText()))
        except stress.StressDictionaryError as exc:
            self._show(_problem_text(exc), "error")
        except OSError:
            text = tr(
                "Не удалось сохранить. Проверьте файл настроек.",
                "Could not save. Check the settings file.",
            )
            self._show(text, "error")
        else:
            text = tr(
                "Сохранено. Действует со следующего сообщения.",
                "Saved. Applied from the next message.",
            )
            self._show(text, "success")
