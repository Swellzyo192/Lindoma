from __future__ import annotations

from typing import cast

from PyQt6.QtWidgets import QComboBox, QLineEdit, QPushButton, QVBoxLayout, QWidget

from lindoma.core import mention_speech
from lindoma.ui.cards import caption, label
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state


class MentionSection(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mode = QComboBox()
        for key, ru, en in (
            ("for", "Для [ник]", "For [name]"),
            ("addressed", "Обращение к [нику]", "Addressed to [name]"),
            ("name", "Только ник", "Name only"),
            ("legacy", "Собака [ник]", "At [name]"),
            ("custom", "Своя фраза", "Custom phrase"),
        ):
            self.mode.addItem(tr(ru, en), key)
        self.prefix = QLineEdit()
        self.prefix.setMaxLength(mention_speech.MAX_PREFIX)
        self.prefix.setPlaceholderText(tr("Своя фраза", "Custom phrase"))
        self.prefix_caption = caption(tr("Фраза обращения", "Address prefix"), self.prefix)
        self.preview = label("", "muted")
        self.status = label("", "muted")
        self.save_button = QPushButton(tr("Сохранить обращения", "Save mentions"))
        self.save_button.clicked.connect(self.save)
        try:
            saved = mention_speech.load()
        except OSError:
            self.save_button.setEnabled(False)
            saved = mention_speech.MentionSettings()
            self.status.setText(tr("Не удалось прочитать настройки.", "Could not read settings."))
        self.mode.setCurrentIndex(self.mode.findData(saved.mode))
        self.prefix.setText(saved.prefix)
        self.mode.currentIndexChanged.connect(self._sync)
        self.prefix.textChanged.connect(self._sync)
        layout = QVBoxLayout(self)
        layout.addWidget(caption(tr("Как читать @упоминания", "How to read @mentions"), self.mode))
        layout.addWidget(self.mode)
        layout.addWidget(self.prefix_caption)
        layout.addWidget(self.prefix)
        layout.addWidget(self.preview)
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        self._sync()

    def _draft(self) -> mention_speech.MentionSettings:
        return mention_speech.MentionSettings(
            cast("str", self.mode.currentData()), self.prefix.text()
        )

    def _sync(self) -> None:
        draft = self._draft()
        custom = draft.mode == "custom"
        self.prefix.setVisible(custom)
        self.prefix_caption.setVisible(custom)
        ru = mention_speech.render("@Alex привет!", draft, russian=True, platform=None)
        en = mention_speech.render("@Alex hello!", draft, russian=False, platform=None)
        self.preview.setText(f"{ru}\n{en}")

    def save(self) -> None:
        try:
            mention_speech.save(self._draft())
        except (ValueError, OSError):
            self.status.setText(
                tr(
                    "Не сохранено: проверьте фразу и фильтры.",
                    "Not saved: check the phrase and filters.",
                )
            )
            set_style_state(self.status, "role", "error")
        else:
            self.status.setText(tr("Сохранено.", "Saved."))
            set_style_state(self.status, "role", "success")
