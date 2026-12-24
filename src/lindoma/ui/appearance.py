"""Non-modal appearance settings; commands save and update the live application."""

from PyQt6.QtCore import QSignalBlocker
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from lindoma.core.settings_store import SettingsFormatError
from lindoma.ui.theme import ACCENTS, MODES, Appearance, palette_for, theme_manager


class AppearanceDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.manager = theme_manager()
        self.setWindowTitle("Настройки · Lindoma")
        self.resize(420, 270)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)
        title = QLabel("Оформление")
        title.setProperty("role", "title")
        root.addWidget(title)
        note = QLabel("Изменения применяются сразу во всех окнах.")
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        root.addWidget(note)
        form = QFormLayout()
        self.mode = QComboBox()
        self.accent = QComboBox()
        for control, name, label, options in (
            (self.mode, "appearance-mode", "&Тема", MODES),
            (self.accent, "appearance-accent", "&Цвет акцента", ACCENTS),
        ):
            control.setObjectName(name)
            for key, text in options.items():
                control.addItem(text, key)
            form.addRow(label, control)
        root.addLayout(form)
        self.error = QLabel()
        self.error.setProperty("role", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        root.addWidget(self.error)
        root.addStretch()
        buttons = QHBoxLayout()
        self.reset = QPushButton("Вернуть по умолчанию")
        self.reset.setToolTip("Ночная тема и мятный акцент")
        self.reset.clicked.connect(lambda: self._save(Appearance()))
        buttons.addWidget(self.reset)
        buttons.addStretch()
        close = QPushButton("Закрыть")
        close.setProperty("role", "accent")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        root.addLayout(buttons)
        self.manager.changed.connect(self.sync)
        self.sync()
        self.mode.currentIndexChanged.connect(self._edited)
        self.accent.currentIndexChanged.connect(self._edited)

    def sync(self):
        choice = self.manager.active
        with QSignalBlocker(self.mode), QSignalBlocker(self.accent):
            self.mode.setCurrentIndex(self.mode.findData(choice.mode))
            self.accent.setCurrentIndex(self.accent.findData(choice.accent))
            for i, key in enumerate(ACCENTS):
                swatch = QPixmap(16, 16)
                swatch.fill(QColor(palette_for(Appearance(choice.mode, key)).ACCENT))
                self.accent.setItemIcon(i, QIcon(swatch))
        self.reset.setEnabled(choice != Appearance())

    def _edited(self):
        self._save(Appearance(self.mode.currentData(), self.accent.currentData()))

    def _save(self, choice):
        try:
            self.manager.save(choice)
        except SettingsFormatError:
            self.sync()
            self.error.setText(
                "Файл настроек повреждён и не изменён. Сохраните его копию и восстановите корректный JSON."
            )
            self.error.show()
        except TimeoutError:
            self.sync()
            self.error.setText("Файл настроек занят. Повторите изменение через несколько секунд.")
            self.error.show()
        except OSError:
            self.sync()
            self.error.setText(
                "Не удалось сохранить оформление. Проверьте права на папку настроек."
            )
            self.error.show()
        else:
            self.error.hide()
