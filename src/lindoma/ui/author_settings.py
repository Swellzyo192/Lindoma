"""Spoken author option shared by desktop pronunciation settings."""
from pathlib import Path

from PyQt6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from lindoma.core import author_speech
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain

_CHOICES = (
    ("never", "Никогда", "Never"),
    ("always", "Всегда", "Always"),
    ("change", "При смене автора", "When the author changes"),
)


class AuthorSpeechSettings(QGroupBox):
    def __init__(self, parent: QWidget | None = None, *, settings_path: Path | None = None) -> None:
        super().__init__(tr("Автор сообщения", "Message author"), parent)
        self._settings_path = settings_path
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.mode = QComboBox()
        self.mode.setAccessibleName(tr("Озвучивать имя автора", "Read the author's name"))
        for key, ru, en in _CHOICES:
            self.mode.addItem(tr(ru, en), key)
        form.addRow(tr("Озвучивать имя автора", "Read the author's name"), self.mode)
        layout.addLayout(form)
        hint = QLabel(tr(
            "Имя произносится перед сообщением тем же голосом. При выборе облачного голоса "
            "включение этой функции также передаёт безопасное имя автора облачной службе. "
            "Небезопасные и слишком длинные имена пропускаются. При озвучке имён одинаковые сообщения не объединяются. Настройка действует со следующего подключения. Тестовый чат не имеет автора.",
            "The same voice reads the name before the message. Enabling this with a cloud voice "
            "also sends the approved author name to the cloud service. "
            "Unsafe or overlong names are omitted. Duplicate grouping is inactive while author names are enabled. Applies on the next connection. Test Chat has no author."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.save = QPushButton(tr("Сохранить озвучку авторов", "Save author announcements"))
        layout.addWidget(self.save)
        self.status = plain(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.mode.setCurrentIndex(max(0, self.mode.findData(author_speech.load(settings_path))))
        self.mode.currentIndexChanged.connect(self.status.clear)
        self.save.clicked.connect(self._save)

    def _save(self) -> None:
        value = self.mode.currentData()
        mode: author_speech.AuthorMode = "always" if value == "always" else "change" if value == "change" else "never"
        try:
            author_speech.save(mode, self._settings_path)
        except (ValueError, OSError):
            self.status.setText(tr("Не удалось сохранить настройки.", "Could not save settings."))
            return
        self.status.setText(tr("Настройка сохранена.", "Setting saved."))
