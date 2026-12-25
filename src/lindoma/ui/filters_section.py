"""The settings section with the chat filters."""

from __future__ import annotations

from dataclasses import replace

from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.message_filters import (
    LINK_REPLACEMENT,
    SWEAR_REPLACEMENT,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.ui.cards import caption, label
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state

_MAX_SECONDS = 3600


def _seconds(minimum: float, value: float) -> QDoubleSpinBox:
    editor = QDoubleSpinBox()
    editor.setDecimals(1)
    editor.setRange(minimum, _MAX_SECONDS)
    editor.setValue(value)
    return editor


def _action(replacement: str, selected: str) -> QComboBox:
    editor = QComboBox()
    editor.addItem(tr("Пропускать сообщение", "Skip the message"), "skip")
    editor.addItem(tr("Заменять на «{0}»", "Replace with “{0}”").format(replacement), "replace")
    editor.setCurrentIndex(editor.findData(selected))
    return editor


class FiltersSection(QWidget):
    """Edits the filters of the profile; a running session keeps the ones it started with."""

    def __init__(self) -> None:
        super().__init__()
        saved = load_filter_settings()
        self.cooldown = _seconds(0, saved.cooldown_seconds)
        self.cooldown.setSpecialValueText(tr("выключено", "off"))
        self.age = _seconds(1, saved.max_message_age_s)
        self.links = _action(LINK_REPLACEMENT, saved.link_mode)
        self.words = QPlainTextEdit("\n".join(saved.swear_words))
        self.words.setPlaceholderText(tr("По одному слову на строке", "One word per line"))
        self.word_action = _action(SWEAR_REPLACEMENT, saved.swear_mode)
        self.save_button = QPushButton(tr("Сохранить фильтры", "Save filters"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        self.status = label(
            tr("Действуют со следующего запуска озвучки.", "Applied on the next start of speech."),
            "muted",
        )
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        rows: tuple[tuple[str, QWidget], ...] = (
            (tr("Пауза на зрителя, с", "Pause per viewer, s"), self.cooldown),
            (tr("Пропускать старше, с", "Skip older than, s"), self.age),
            (tr("Ссылки", "Links"), self.links),
            (tr("Запрещённые слова", "Blocked words"), self.words),
            (tr("При совпадении", "On a match"), self.word_action),
        )
        for text, editor in rows:
            form.addRow(caption(text, editor), editor)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()

    def save(self) -> None:
        words = (line.strip() for line in self.words.toPlainText().splitlines())
        settings = replace(
            load_filter_settings(),
            cooldown_seconds=self.cooldown.value(),
            max_message_age_s=self.age.value(),
            link_mode=str(self.links.currentData()),
            swear_words=[word for word in words if word],
            swear_mode=str(self.word_action.currentData()),
        )
        try:
            save_filter_settings(settings)
        except OSError:
            set_style_state(self.status, "role", "error")
            self.status.setText(
                tr(
                    "Не удалось сохранить фильтры. Проверьте файл настроек.",
                    "Could not save the filters. Check the settings file.",
                )
            )
        else:
            set_style_state(self.status, "role", "success")
            self.status.setText(
                tr(
                    "Сохранено. Действуют со следующего запуска озвучки.",
                    "Saved. Applied on the next start of speech.",
                )
            )
