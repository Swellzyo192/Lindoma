"""Live chat author display names are opt-in, especially for a cloud voice."""

from __future__ import annotations

from PyQt6.QtWidgets import QComboBox, QPushButton, QVBoxLayout, QWidget

from lindoma.core import author_speech
from lindoma.ui.cards import caption, label
from lindoma.ui.i18n import tr


class AuthorSettings(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mode = QComboBox()
        for mode, ru, en in (
            (author_speech.AuthorMode.NEVER, "Никогда", "Never"),
            (author_speech.AuthorMode.ALWAYS, "Всегда", "Always"),
            (author_speech.AuthorMode.CHANGE, "При смене автора", "When the author changes"),
        ):
            self.mode.addItem(tr(ru, en), mode.value)
        self.mode.setCurrentIndex(self.mode.findData(author_speech.load().value))
        self.save_button = QPushButton(tr("Сохранить режим имён", "Save author mode"))
        self.save_button.clicked.connect(self.save)
        self.status = label("", "muted")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(caption(tr("Читать имена авторов", "Read author names"), self.mode))
        layout.addWidget(self.mode)
        layout.addWidget(
            label(
                tr(
                    "Облачный голос получает имя. Повторы не объединяются.",
                    "Cloud voices receive the name. Repeats stay separate.",
                ),
                "muted",
            )
        )
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)

    def save(self) -> None:
        try:
            author_speech.save(author_speech.AuthorMode(self.mode.currentData()))
        except (OSError, ValueError):
            self.status.setText(tr("Не удалось сохранить режим.", "Could not save this mode."))
        else:
            self.status.setText(
                tr("Сохранено для следующего подключения.", "Saved for the next connection.")
            )
