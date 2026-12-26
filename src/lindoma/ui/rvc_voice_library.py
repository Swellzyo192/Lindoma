"""Endpoint-scoped RVC voice bookmarks (separate from TTS models)."""

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from lindoma.plugins.audio import read_plugin_settings
from lindoma.plugins.voice_library import (
    RvcVoiceProfile,
    delete_profile,
    list_profiles,
    save_profile,
    select_profile,
)
from lindoma.ui.i18n import tr


class RvcVoiceLibrary(QScrollArea):
    model_changed = pyqtSignal()
    test_chat = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        self.endpoint = QLabel()
        self.endpoint.setWordWrap(True)
        layout.addWidget(self.endpoint)
        hint = QLabel(
            tr(
                "Это закладки моделей RVC, а не голоса TTS. Загрузите модель на сервере самостоятельно. Доступность не проверяется.",
                "These are RVC bookmarks, not TTS voices. Load the model on the server yourself. Availability is not checked.",
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.listing = QListWidget()
        self.listing.setAccessibleName(tr("Сохранённые голоса RVC", "Saved RVC voices"))
        layout.addWidget(self.listing)
        self.name, self.model = QLineEdit(), QLineEdit()
        for edit in (self.name, self.model):
            edit.setMaxLength(64)
        self.model.setPlaceholderText(
            tr("Оставьте пустым для текущей модели", "Leave blank for the current model")
        )
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(tr("Название", "Display name"), self.name)
        form.addRow(tr("ID модели", "Model ID"), self.model)
        layout.addLayout(form)
        self.rows = []
        self.actions = []
        for ru, en, cmd in (
            ("Добавить / переименовать", "Add / rename", "save"),
            ("Выбрать голос", "Use voice", "use"),
            ("Удалить закладку", "Remove bookmark", "delete"),
            ("В тестовый чат", "Open test chat", "test"),
        ):
            btn = QPushButton(tr(ru, en))
            btn.clicked.connect(lambda _, c=cmd: self.run(c))
            layout.addWidget(btn)
            if cmd in ("use", "delete"):
                self.actions.append(btn)
        self.listing.currentRowChanged.connect(self._selection)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._selection(-1)

    def _selection(self, row):
        valid = 0 <= row < len(self.rows)
        for btn in self.actions:
            btn.setEnabled(valid)
        if valid:
            profile = self.rows[row]
            self.name.setText(profile.name)
            self.model.setText(profile.model_id)

    def refresh(self):
        self.listing.clear()
        self.rows = []
        try:
            cfg = read_plugin_settings()
            self.rows = [p for p in list_profiles() if (p.host, p.port) == (cfg.host, cfg.port)]
            self.endpoint.setText(
                tr("Сервер из настроек: ", "Configured server: ")
                + f"[{cfg.host}]:{cfg.port} · {cfg.model_id}"
            )
        except (ValueError, OSError):
            self.endpoint.setText(tr("Библиотека недоступна", "Library unavailable"))
        self.listing.addItems([f"{p.name}  ·  {p.model_id}" for p in self.rows])
        self._selection(-1)

    def run(self, cmd):
        try:
            if cmd == "test":
                self.test_chat.emit()
                return
            if cmd == "save":
                cfg = read_plugin_settings()
                if not cfg.enabled:
                    raise ValueError("disabled")
                save_profile(
                    RvcVoiceProfile(
                        self.name.text().strip(),
                        self.model.text().strip() or cfg.model_id,
                        cfg.host,
                        cfg.port,
                    )
                )
            else:
                index = self.listing.currentRow()
                if not 0 <= index < len(self.rows):
                    return
                if cmd == "delete":
                    from PyQt6.QtWidgets import QMessageBox

                    if (
                        QMessageBox.question(
                            self,
                            tr("Удалить закладку?", "Remove bookmark?"),
                            tr(
                                "Удалить закладку «{0}»? Сама модель на сервере останется.",
                                "Remove the bookmark “{0}”? The model on the server will be kept.",
                            ).format(self.rows[index].name),
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                            QMessageBox.StandardButton.No,
                        )
                        != QMessageBox.StandardButton.Yes
                    ):
                        return
                    delete_profile(self.rows[index])
                    self.name.clear()
                    self.model.clear()
                else:
                    select_profile(self.rows[index])
                if cmd == "use":
                    self.model_changed.emit()
            self.refresh()
        except (ValueError, OSError):
            self.status.setText(
                tr(
                    "Изменения не сохранены. Проверьте название, ID и настройки плагина.",
                    "Not saved. Check the name, ID and plugin settings.",
                )
            )
        else:
            self.status.setText(tr("Сохранено.", "Saved."))
