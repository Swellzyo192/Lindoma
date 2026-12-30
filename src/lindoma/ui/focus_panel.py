"""Configure exact addresses and switch focus for newly received messages."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSignalBlocker
from PyQt6.QtWidgets import QCheckBox, QFormLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from lindoma.core import focus_mode
from lindoma.ui.cards import caption, label
from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from lindoma.core.runtime import SimpleModeController


class FocusPanel(QWidget):
    def __init__(self, controller: SimpleModeController) -> None:
        super().__init__()
        self._controller = controller
        self._settings = focus_mode.load()
        self._platform = "twitch"
        self.toggle = QCheckBox(tr("Только обращения ко мне", "Only messages addressed to me"))
        self.configure = QPushButton(tr("Настроить обращения", "Configure addresses"))
        self.configure.setCheckable(True)
        self.editor = QWidget()
        form = QFormLayout(self.editor)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.twitch = self._field(
            form, tr("Ники Twitch", "Twitch aliases"), self._settings.twitch_aliases
        )
        self.youtube = self._field(
            form, tr("Ники YouTube", "YouTube aliases"), self._settings.youtube_aliases
        )
        self.prefixes = self._field(
            form,
            tr("Начало сообщения", "Message starts with"),
            self._settings.prefixes,
        )
        self.twitch.setPlaceholderText("@channel")
        self.youtube.setPlaceholderText("@handle")
        self.prefixes.setPlaceholderText(tr("Вопрос", "Question"))
        form.addRow(
            label(
                tr(
                    "До восьми значений в каждом поле, через запятую.",
                    "Up to eight values per field, separated by commas.",
                ),
                "muted",
            )
        )
        self.save = QPushButton(tr("Сохранить обращения", "Save addresses"))
        form.addRow(self.save)
        self.status = label("", "muted")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.toggle, self.configure, self.editor, self.status):
            layout.addWidget(widget)
        self.editor.hide()
        self.status.hide()
        self.configure.toggled.connect(self.editor.setVisible)
        self.save.clicked.connect(self._save_fields)
        self.toggle.toggled.connect(self._set_enabled)
        self._sync()

    @staticmethod
    def _field(form: QFormLayout, title: str, values: tuple[str, ...]) -> QLineEdit:
        field = QLineEdit(", ".join(values))
        field.setMaxLength((focus_mode.MAX_LENGTH + 3) * focus_mode.MAX_TARGETS)
        form.addRow(caption(title, field), field)
        return field

    def set_platform(self, platform: str) -> None:
        self._platform = platform
        self._sync()

    def _sync(self) -> None:
        available = self._settings.configured(self._platform)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(available and self._settings.enabled)
        self.toggle.setEnabled(available)
        self.toggle.setToolTip(
            ""
            if available
            else tr(
                "Сначала укажите свой ник или начало сообщения.",
                "Enter your alias or a message prefix first.",
            )
        )

    def _set_enabled(self) -> None:
        self._persist(replace(self._settings, enabled=self.toggle.isChecked()))

    def _save_fields(self) -> None:
        def entries(field: QLineEdit) -> tuple[str, ...]:
            return tuple(text.strip() for text in field.text().split(",") if text.strip())

        self._persist(
            replace(
                self._settings,
                twitch_aliases=entries(self.twitch),
                youtube_aliases=entries(self.youtube),
                prefixes=entries(self.prefixes),
            )
        )

    def _persist(self, draft: focus_mode.FocusSettings) -> None:
        try:
            self._settings = focus_mode.save(draft)
        except ValueError:
            status = tr(
                "Проверьте длину и написание обращений.", "Check the addresses and their lengths."
            )
        except OSError:
            status = tr("Не удалось сохранить обращения.", "Could not save the addresses.")
        else:
            self._controller.set_focus(self._settings)
            status = tr("Сохранено для новых сообщений.", "Saved for new messages.")
        self._sync()
        self.status.setText(status)
        self.status.show()
