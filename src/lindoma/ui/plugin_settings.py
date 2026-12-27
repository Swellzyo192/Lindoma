"""Explicit opt-in settings for the local audio conversion plugin."""
from dataclasses import replace

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit,
                             QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from lindoma.plugins.audio import AUDIO_PLUGINS, AudioPluginSettings, read_plugin_settings, save_plugin_settings
from lindoma.ui.i18n import tr
from lindoma.ui.number_stepper import add_number_row


class PluginSettingsPanel(QWidget):
    settings_changed = pyqtSignal()

    def __init__(self, parent: QWidget | None=None, *, embedded: bool=False) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        if embedded:
            page_widget = self
            root = outer
        else:
            scroll = QScrollArea(self)
            scroll.setWidgetResizable(True)
            page_widget = QWidget()
            scroll.setWidget(page_widget)
            outer.addWidget(scroll)
            root = QVBoxLayout(page_widget)
        page_widget.setObjectName("plugin-manager")
        page = root
        if not embedded:
            title = QLabel(tr("Аудиоплагины", "Audio plugins"))
            title.setProperty("role", "title")
            root.addWidget(title)
        for info in AUDIO_PLUGINS.values():
            label = QLabel(f"{info.plugin_id.upper()} · API v{info.api_version} · {info.input_format}")
            label.setWordWrap(True)
            root.addWidget(label)
        self.state = QLabel()
        self.state.setWordWrap(True)
        root.addWidget(self.state)
        self.details = QPushButton(tr("Параметры RVC", "RVC settings"))
        self.details.setCheckable(True)
        root.addWidget(self.details)
        self.disable = QPushButton(tr("Выключить RVC", "Disable RVC"))
        root.addWidget(self.disable)
        self.editor = QWidget()
        root.addWidget(self.editor)
        self.details.toggled.connect(self.editor.setVisible)
        self.editor.hide()
        root = QVBoxLayout(self.editor)
        note = QLabel(tr(
            "Сервер не входит в portable. Запустите доверенный сервер Simple RVC API и загрузите модель на сервере. "
            "Lindoma передаёт ему синтезированную речь (локальный сервер может её хранить), а не исходный текст или токены. "
            "Автономный режим блокирует передачу. Приложение не скачивает и не запускает модели RVC.",
            "The portable build does not include the server. Start a trusted Simple RVC API server and load a model there. Lindoma sends synthesized "
            "speech (the local server might retain it), not the original text or credentials. Offline mode blocks the transfer. "
            "Lindoma does not download or run RVC models."))
        note.setWordWrap(True)
        root.addWidget(note)
        self.enabled = QCheckBox(tr("RVC в тестовом чате", "RVC in test chat"))
        self.live = QCheckBox(tr("Также в трансляции", "Also on live streams"))
        self.fallback = QCheckBox(tr("Исходный голос при ошибке", "Original voice on error"))
        for box in (self.enabled, self.live, self.fallback):
            root.addWidget(box)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.host = QComboBox()
        self.host.addItems(["127.0.0.1", "::1"])
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.model = QLineEdit()
        self.model.setMaxLength(64)
        self.model.setPlaceholderText(tr("ID загруженной модели, не путь к файлу", "Loaded model ID, not a file path"))
        form.addRow(tr("Локальный адрес", "Loopback address"), self.host)
        add_number_row(form, tr("Порт RVC", "RVC port"), self.port)
        form.addRow(tr("ID модели", "Model ID"), self.model)
        root.addLayout(form)
        docs = QLabel("Simple RVC API: https://github.com/uziproj/rvc")
        docs.setWordWrap(True)
        root.addWidget(docs)
        self.apply = QPushButton(tr("Сохранить настройки RVC", "Save RVC settings"))
        root.addWidget(self.apply)
        self.status = QLabel()
        self.status.setWordWrap(True)
        page.addWidget(self.status)
        if not embedded:
            page.addStretch()
        self._loaded_widgets: tuple[bool, bool, bool, str, int, str] | None = None
        self.reload()
        self.enabled.toggled.connect(self._controls)
        self._controls(self.enabled.isChecked())
        self.apply.clicked.connect(self._save)
        self.disable.clicked.connect(self._disable)

    def _editor_values(self) -> tuple[bool, bool, bool, str, int, str]:
        return (self.enabled.isChecked(), self.live.isChecked(), self.fallback.isChecked(),
                self.host.currentText(), self.port.value(), self.model.text())

    def reload(self) -> None:
        dirty = self._loaded_widgets is not None and self._editor_values() != self._loaded_widgets
        previous = getattr(self, "_saved", None)
        valid = True
        try:
            cfg = read_plugin_settings()
        except (ValueError, OSError):
            valid = False
            cfg = AudioPluginSettings()
            self.status.setText(tr("Не удалось прочитать настройки RVC.", "Could not read RVC settings."))
        self._summary(cfg, valid)
        if dirty:
            if valid and cfg != previous:
                self.status.setText(tr("Сохранённые настройки RVC изменились. Черновик оставлен; проверьте его перед сохранением.",
                                       "Saved RVC settings changed. Your draft was retained; review it before saving."))
            return
        if valid:
            self.status.clear()
        self.enabled.setChecked(cfg.enabled)
        self.live.setChecked(cfg.live_enabled)
        self.fallback.setChecked(cfg.fallback_original)
        self.port.setValue(cfg.port)
        self.host.setCurrentText(cfg.host)
        self.model.setText(cfg.model_id)
        self._loaded_widgets = self._editor_values()

    def _summary(self, cfg: AudioPluginSettings, valid: bool=True) -> None:
        self._saved = cfg
        self.disable.setEnabled(not valid or cfg.enabled)
        if not valid:
            self.state.setText(tr("Настройки недействительны.", "Invalid settings."))
            return
        mode = (tr("Выключен", "Disabled") if not cfg.enabled else
                tr("Тестовый чат и трансляция", "Test chat and live streams") if cfg.live_enabled else
                tr("Только тестовый чат", "Test chat only"))
        self.state.setText(mode + " · " + tr("Настройки корректны; сервер не проверен.",
                                             "Valid settings; server not checked."))

    def _disable(self) -> None:
        try:
            cfg = replace(self._saved, enabled=False, live_enabled=False, fallback_original=False)
            save_plugin_settings(cfg)
        except (ValueError, OSError):
            self.status.setText(tr("Не удалось выключить RVC.", "Could not disable RVC."))
            return
        self.enabled.setChecked(False)
        self.live.setChecked(False)
        self.fallback.setChecked(False)
        self.host.setCurrentText(cfg.host)
        self.port.setValue(cfg.port)
        self.model.setText(cfg.model_id)
        self._summary(cfg)
        self._loaded_widgets = self._editor_values()
        self.status.setText(tr("RVC выключен.", "RVC disabled."))
        self.settings_changed.emit()

    def _controls(self, enabled: bool) -> None:
        for control in (self.live, self.fallback, self.host, self.port, self.model):
            control.setEnabled(enabled)

    def _save(self) -> None:
        enabled = self.enabled.isChecked()
        model = self.model.text().strip()
        if enabled and not model:
            self.status.setText(tr("Введите ID модели, загруженной на сервере.", "Enter the ID of a model loaded on the server."))
            self.model.setFocus()
            return
        try:
            cfg = AudioPluginSettings(
                enabled=enabled, live_enabled=enabled and self.live.isChecked(),
                fallback_original=enabled and self.fallback.isChecked(), host=self.host.currentText(),
                port=self.port.value(), model_id=model)
            save_plugin_settings(cfg)
        except (OSError, ValueError):
            self.status.setText(tr("Не удалось сохранить. Проверьте ID модели и файл настроек.",
                                   "Could not save. Check the model ID and settings file."))
        else:
            self._summary(cfg)
            if not enabled:
                self.live.setChecked(False)
                self.fallback.setChecked(False)
            self._loaded_widgets = self._editor_values()
            self.status.setText(tr("Настройки RVC сохранены.", "RVC settings saved."))
            self.settings_changed.emit()
