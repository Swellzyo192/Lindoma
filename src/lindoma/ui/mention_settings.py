"""Compact, localized viewer-mention pronunciation settings."""

from pathlib import Path

from PyQt6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit,
                             QPushButton, QVBoxLayout, QWidget)

from lindoma.core import mention_speech
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain


_CHOICES = (
    ("for", "Для [ник]", "For [nickname]"),
    ("addressed", "Обращение к [ник]", "Addressed to [nickname]"),
    ("name", "Только ник", "Name only"),
    ("legacy", "Собака [ник]", "Legacy @ (at [nickname])"),
    ("custom", "Своя фраза", "Custom prefix"),
)


class MentionSpeechSettings(QGroupBox):
    def __init__(self, parent: QWidget | None = None, *, settings_path: Path | None = None) -> None:
        super().__init__(tr("Обращения в чате", "Chat mentions"), parent)
        self._settings_path = settings_path
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)
        self.mode = QComboBox()
        self.mode.setObjectName("mentionSpeechMode")
        self.mode.setAccessibleName(tr("Озвучка обращений", "Mention pronunciation"))
        for key, ru, en in _CHOICES:
            self.mode.addItem(tr(ru, en), key)
        form.addRow(tr("Озвучивать @ник", "Read @nickname as"), self.mode)
        self.prefix = QLineEdit()
        self.prefix.setObjectName("mentionSpeechPrefix")
        self.prefix.setMaxLength(mention_speech.MAX_PREFIX)
        self.prefix.setAccessibleName(tr("Своя фраза обращения", "Custom mention prefix"))
        form.addRow(tr("Своя фраза", "Custom prefix"), self.prefix)
        self._prefix_label = form.labelForField(self.prefix)
        self.preview = plain(QLabel())
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        hint = QLabel(tr("Для упоминаний внутри фразы обычно читается только ник. Почтовые адреса не озвучиваются. "
                         "Изменение действует сразу в тестовом чате и при следующем подключении к трансляции.",
                         "Mentions within a sentence normally read only the nickname. Email addresses are never spoken. "
                         "Changes apply immediately to Test Chat and on the next stream connection."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.save = QPushButton(tr("Сохранить озвучку обращений", "Save mention pronunciation"))
        self.save.setObjectName("saveMentionSpeech")
        layout.addWidget(self.save)
        self.status = plain(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.mode.currentIndexChanged.connect(self._edited)
        self.prefix.textChanged.connect(self._edited)
        self.save.clicked.connect(self._save)
        try:
            saved = mention_speech.load(settings_path)
        except (ValueError, OSError):
            self.save.setEnabled(False)
            self.mode.setEnabled(False)
            self.prefix.setEnabled(False)
            self.status.setText(tr("Не удалось открыть настройки обращений.", "Could not open mention settings."))
            return
        self.mode.setCurrentIndex(max(0, self.mode.findData(saved.mode)))
        self.prefix.setText(saved.prefix)
        self._sync()
        self.status.clear()

    def _draft(self) -> mention_speech.MentionSettings:
        mode = str(self.mode.currentData())
        prefix = self.prefix.text().strip()
        if mode != "custom" and not mention_speech.valid_prefix(prefix):
            prefix = ""
        return mention_speech.MentionSettings(mode=mode, prefix=prefix)

    def _sync(self) -> None:
        draft = self._draft()
        custom = draft.mode == "custom"
        self.prefix.setVisible(custom)
        if self._prefix_label is not None:
            self._prefix_label.setVisible(custom)
        valid = not custom or mention_speech.valid_prefix(draft.prefix)
        self.save.setEnabled(valid)
        if not valid:
            self.preview.setText(tr("Введите короткую фразу без ссылок и адресов.", "Enter a short phrase without links or addresses."))
            return
        ru = mention_speech.render("@Alex привет!", draft, russian=True, platform=None)
        en = mention_speech.render("@Alex hello!", draft, russian=False, platform=None)
        self.preview.setText("RU: " + ru + "\nEN: " + en)

    def _edited(self, *_: object) -> None:
        self.status.clear()
        self._sync()

    def _save(self) -> None:
        draft = self._draft()
        if draft.mode == "custom" and not mention_speech.valid_prefix(draft.prefix):
            self.status.setText(tr("Не сохранено: проверьте свою фразу.", "Not saved: check the custom prefix."))
            return
        try:
            mention_speech.save(draft, self._settings_path)
        except ValueError:
            self.status.setText(tr("Не сохранено: фраза недопустима или содержит слова из фильтра.",
                                   "Not saved: the prefix is invalid or contains blocked words."))
            return
        except OSError:
            self.status.setText(tr("Не удалось сохранить настройки. Проверьте файл настроек.",
                                   "Could not save mention settings. Check the settings file."))
            return
        self.status.setText(tr("Настройки обращений сохранены.", "Mention settings saved."))
