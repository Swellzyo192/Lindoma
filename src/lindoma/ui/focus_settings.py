"""Inline focus settings: the saved snapshot and editable lists are independent."""

from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QFormLayout, QLabel, QLineEdit, QPushButton,
                             QVBoxLayout, QWidget)

from lindoma.core import focus_mode
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain


class FocusSettingsPanel(QWidget):
    changed = pyqtSignal(object)

    def __init__(self, platform: str, *, settings_path: Path | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._path = settings_path
        self._platform = platform
        self._read_error = False
        try:
            self._saved = focus_mode.load(settings_path)
        except (ValueError, OSError):
            self._saved = focus_mode.FocusSettings()
            self._read_error = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.toggle = QCheckBox(tr("Только обращения ко мне", "Only messages addressed to me"))
        self.toggle.setObjectName("focusEnabled")
        layout.addWidget(self.toggle)
        self.availability = plain(QLabel())
        self.availability.setWordWrap(True)
        self.availability.setProperty("role", "muted")
        layout.addWidget(self.availability)
        self.configure = QPushButton(tr("Настроить обращения", "Configure addresses"))
        self.configure.setObjectName("focusConfigure")
        self.configure.setCheckable(True)
        layout.addWidget(self.configure)
        self.editor = QWidget()
        editor_layout = QVBoxLayout(self.editor)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        hint = QLabel(tr("До 8 значений в каждом поле, через запятую. Ник можно указать с @ или без него. "
                         "Префикс проверяется в начале сообщения. Изменения затрагивают только новые сообщения.",
                         "Up to 8 entries per field, separated by commas. Nicknames may start with @. "
                         "Prefixes match at the start of a message. Changes only affect newly arriving messages."))
        hint.setWordWrap(True)
        editor_layout.addWidget(hint)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        editor_layout.addLayout(form)
        self.twitch = self._field(form, tr("Ники Twitch", "Twitch aliases"), "focusTwitchAliases",
                                  "@streamer, @alias", self._saved.twitch_aliases)
        self.youtube = self._field(form, tr("Ники YouTube", "YouTube aliases"), "focusYoutubeAliases",
                                   "@streamer, @alias", self._saved.youtube_aliases)
        self.prefixes = self._field(form, tr("Префиксы", "Prefixes"), "focusPrefixes",
                                    tr("Стример, Вопрос стримеру", "Streamer, Question for streamer"), self._saved.prefixes)
        self.twitch.setToolTip(tr("До 25 символов: латинские буквы, цифры и _.", "Up to 25 characters: Latin letters, digits and _."))
        self.youtube.setToolTip(tr("До 30 символов: буквы, цифры, _, . и -.", "Up to 30 characters: letters, digits, _, . and -."))
        self.prefixes.setToolTip(tr("До 32 символов: буквы, цифры, пробелы, _, . и -.",
                                    "Up to 32 characters: letters, digits, spaces, _, . and -."))
        self.save = QPushButton(tr("Сохранить обращения", "Save addresses"))
        self.save.setObjectName("focusSave")
        editor_layout.addWidget(self.save)
        layout.addWidget(self.editor)
        self.editor.hide()
        self.feedback = plain(QLabel())
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.configure.toggled.connect(self.editor.setVisible)
        self.toggle.toggled.connect(self._toggle)
        self.save.clicked.connect(self._save)
        for field in (self.twitch, self.youtube, self.prefixes):
            field.textChanged.connect(self.feedback.clear)
        self._sync()

    @staticmethod
    def _field(form: QFormLayout, label: str, name: str, placeholder: str,
               values: tuple[str, ...]) -> QLineEdit:
        field = QLineEdit(", ".join(values))
        field.setObjectName(name)
        field.setAccessibleName(label)
        field.setPlaceholderText(placeholder)
        field.setMaxLength(1024)
        form.addRow(label, field)
        return field

    @property
    def settings(self) -> focus_mode.FocusSettings:
        return self._saved

    def set_platform(self, platform: str) -> None:
        self._platform = platform
        self._sync()

    def _sync(self) -> None:
        configured = self._saved.configured_for(self._platform)
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(self._saved.enabled and configured)
        self.toggle.setEnabled(configured and not self._read_error)
        self.save.setEnabled(not self._read_error)
        if self._read_error:
            detail = tr("Не удалось прочитать настройки обращений.", "Could not read focus settings.")
        elif not configured:
            platform = "YouTube" if self._platform == "youtube" else "Twitch"
            detail = tr("Добавьте ник {0} или префикс, чтобы включить режим.",
                        "Add a {0} nickname or a prefix to enable this mode.").format(platform)
            if self._saved.enabled:
                detail += " " + tr("Режим сохранён, но не действует для этой платформы.",
                                   "Focus is saved but inactive on this platform.")
        elif self._saved.enabled:
            detail = tr("В очередь попадают только новые сообщения с обращением.",
                        "Only new addressed messages enter the queue.")
        else:
            detail = ""
        self.availability.setText(detail)
        self.availability.setVisible(bool(detail))

    @staticmethod
    def _entries(field: QLineEdit) -> tuple[str, ...]:
        return tuple(part.strip() for part in field.text().split(",") if part.strip())

    def _persist(self, policy: focus_mode.FocusSettings, *, update_fields: bool = False) -> None:
        try:
            saved = focus_mode.save(policy, self._path)
        except ValueError:
            self.feedback.setText(tr("Не сохранено. Проверьте длину и написание ников и префиксов (не более 8 в поле).",
                                     "Not saved. Check alias and prefix spelling, length and count (up to 8 per field)."))
        except OSError:
            self.feedback.setText(tr("Не удалось записать настройки.", "Could not write focus settings."))
        else:
            self._saved = saved
            if update_fields:
                for field, values in ((self.twitch, saved.twitch_aliases),
                                      (self.youtube, saved.youtube_aliases), (self.prefixes, saved.prefixes)):
                    field.setText(", ".join(values))
            self.feedback.setText(tr("Обращения сохранены.", "Focus settings saved."))
            self.changed.emit(saved)
        self._sync()

    def _toggle(self, enabled: bool) -> None:
        if not self._saved.configured_for(self._platform) or self._read_error:
            self._sync()
            return
        self._persist(replace(self._saved, enabled=enabled))

    def _save(self) -> None:
        if self._read_error:
            return
        self._persist(replace(self._saved, twitch_aliases=self._entries(self.twitch),
                              youtube_aliases=self._entries(self.youtube), prefixes=self._entries(self.prefixes)),
                      update_fields=True)
