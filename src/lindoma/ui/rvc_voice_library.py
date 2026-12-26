"""Endpoint-scoped RVC voice bookmarks (separate from TTS models)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from PyQt6.QtGui import QCloseEvent

if TYPE_CHECKING:
    from lindoma.plugins.audio import RvcVoiceModel

from threading import Event, Thread
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QFormLayout, QLabel, QLineEdit, QListWidget, QPushButton,
                             QScrollArea, QWidget, QVBoxLayout)
from lindoma.plugins.audio import read_plugin_settings
from lindoma.plugins.voice_library import RvcVoiceProfile, delete_profile, list_profiles, save_profile, select_profile
from lindoma.ui.i18n import tr


def _discover_models(host: str, port: int, cancel: Event) -> list[RvcVoiceModel]:
    from lindoma.plugins.audio import list_models
    return list_models(host, port, cancel=cancel)


class RvcVoiceLibrary(QScrollArea):
    model_changed = pyqtSignal()
    test_chat = pyqtSignal()
    _discovery_done = pyqtSignal(int, object, object)

    def __init__(self, parent: QWidget | None=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self._generation = 0
        self._discovery_cancel = None
        self._endpoint = None
        self._found_endpoint = None
        self._found = []
        self._discovery_done.connect(self._receive_models)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        self.endpoint = QLabel()
        self.endpoint.setWordWrap(True)
        layout.addWidget(self.endpoint)
        hint = QLabel(tr("Закладка сохраняет название и ID модели RVC. Саму модель нужно загрузить на сервер.",
                         "A bookmark stores an RVC model’s name and ID. Load the model on your server separately."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.bookmarks_caption = QLabel()
        self.bookmarks_caption.setWordWrap(True)
        layout.addWidget(self.bookmarks_caption)
        self.listing = QListWidget()
        self.listing.setAccessibleName(tr("Сохранённые голоса RVC", "Saved RVC voices"))
        layout.addWidget(self.listing)
        self.discover = QPushButton(tr("Получить список моделей с локального сервера", "Discover models on the local server"))
        self.discover.clicked.connect(self._discover)
        self.discover.setEnabled(False)
        layout.addWidget(self.discover)
        self.discovered = QListWidget()
        self.discovered.setAccessibleName(tr("Доступные модели RVC", "Discovered RVC models"))
        self.discovered.setMaximumHeight(120)
        self.discovered.hide()
        layout.addWidget(self.discovered)
        self.fill_discovered = QPushButton(tr("Подставить выбранную модель в поля", "Fill fields from the selected model"))
        self.fill_discovered.clicked.connect(self._fill_found)
        self.fill_discovered.setEnabled(False)
        self.fill_discovered.hide()
        self.discovered.currentRowChanged.connect(lambda row: self.fill_discovered.setEnabled(0 <= row < len(self._found)))
        layout.addWidget(self.fill_discovered)
        self.name, self.model = QLineEdit(), QLineEdit()
        for edit in (self.name, self.model):
            edit.setMaxLength(64)
        self.model.setPlaceholderText(tr("Оставьте пустым для текущей модели", "Leave blank for the current model"))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(tr("Название", "Display name"), self.name)
        form.addRow(tr("ID модели", "Model ID"), self.model)
        layout.addLayout(form)
        self.rows = []
        self.actions = []
        for ru, en, cmd in (
            ("Сохранить закладку", "Save bookmark", "save"),
            ("Выбрать голос", "Use voice", "use"),
            ("Удалить закладку", "Remove bookmark", "delete"),
            ("В тестовый чат", "Open test chat", "test"),
        ):
            btn = QPushButton(tr(ru, en))
            btn.clicked.connect(lambda _, c=cmd: self.run(c))
            layout.addWidget(btn)
            if cmd == "save":
                self.save_button = btn
            if cmd in ("use", "delete"):
                self.actions.append(btn)
        self.name.textChanged.connect(self._sync_save)
        self.listing.currentRowChanged.connect(self._selection)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._selection(-1)
        self._sync_save()

    def _sync_save(self) -> None:
        self.save_button.setEnabled(self._endpoint is not None and bool(self.name.text().strip()))

    def _selection(self, row: int) -> None:
        has_bookmarks = bool(self.rows)
        self.listing.setVisible(has_bookmarks)
        self.bookmarks_caption.setText(tr("Сохранённые закладки", "Saved bookmarks") if has_bookmarks
                                      else tr("Закладок пока нет. Найдите модель на сервере или укажите её ID.", "No bookmarks yet. Search the server or enter a model ID."))
        valid = 0 <= row < len(self.rows)
        for btn in self.actions:
            btn.setVisible(has_bookmarks)
            btn.setEnabled(valid)
        if valid:
            profile = self.rows[row]
            self.name.setText(profile.name)
            self.model.setText(profile.model_id)

    def refresh(self) -> None:
        self._invalidate_discovery()
        old_endpoint = self._endpoint
        self._endpoint = None
        self.discover.setEnabled(False)
        self.listing.clear()
        self.rows = []
        try:
            cfg = read_plugin_settings()
            self._endpoint = (cfg.host, cfg.port) if cfg.enabled else None
            self.discover.setEnabled(self._endpoint is not None)
            self.rows = [p for p in list_profiles() if (p.host, p.port) == (cfg.host, cfg.port)]
            host = f"[{cfg.host}]" if ":" in cfg.host else cfg.host
            self.endpoint.setText(tr("Сервер: ", "Server: ") + f"{host}:{cfg.port}" +
                                  (f" · {cfg.model_id}" if cfg.model_id else ""))
        except (ValueError, OSError):
            self.endpoint.setText(tr("Библиотека недоступна", "Library unavailable"))
        if old_endpoint is not None and old_endpoint != self._endpoint:
            self.name.clear()
            self.model.clear()
        self._sync_save()
        self.listing.addItems([f"{p.name}  ·  {p.model_id}" for p in self.rows])
        self._selection(-1)

    def _invalidate_discovery(self) -> None:
        self._generation += 1
        if self._discovery_cancel is not None:
            self._discovery_cancel.set()
            self._discovery_cancel = None
        self._found = []
        self._found_endpoint = None
        self.discovered.clear()
        self.discovered.hide()
        self.fill_discovered.hide()
        self.fill_discovered.setEnabled(False)

    def _discover(self) -> None:
        # No discovery at startup or on edits; only an explicit user click.
        self._invalidate_discovery()
        try:
            cfg = read_plugin_settings()
            if not cfg.enabled or (cfg.host, cfg.port) != self._endpoint:
                self.refresh()
                return
            endpoint = self._endpoint
        except (ValueError, OSError):
            return
        from lindoma.core.privacy import offline_enabled
        if offline_enabled():
            self.status.setText(tr("Автономный режим: проверка сервера отключена.", "Offline mode: server discovery is disabled."))
            return
        generation = self._generation
        stop = self._discovery_cancel = Event()
        self.destroyed.connect(lambda _obj=None, event=stop: event.set())
        self.discover.setEnabled(False)
        self.status.setText(tr("Проверяем локальный сервер…", "Checking the local server…"))

        def worker() -> None:
            try:
                models = _discover_models(*endpoint, stop)
            except Exception:
                models = None  # Do not echo network/third-party error contents.
            try:
                self._discovery_done.emit(generation, endpoint, models)
            except RuntimeError:
                pass

        Thread(target=worker, daemon=True, name="lindoma-rvc-model-list").start()

    def _receive_models(self, generation: int, endpoint: tuple[str, int], models: list[RvcVoiceModel] | None) -> None:
        if generation != self._generation or endpoint != self._endpoint:
            return
        self._discovery_cancel = None
        try:
            cfg = read_plugin_settings()
            if not cfg.enabled or (cfg.host, cfg.port) != endpoint:
                self.refresh()
                return
        except (ValueError, OSError):
            self.refresh()
            return
        self.discover.setEnabled(True)
        if models is None:
            self.status.setText(tr("Не удалось получить список моделей.", "Could not retrieve models."))
            return
        self._found = list(models)
        self._found_endpoint = endpoint
        self.discovered.addItems([f"{m.name}  ·  {m.model_id}" for m in self._found])
        self.discovered.setVisible(bool(self._found))
        self.fill_discovered.setVisible(bool(self._found))
        if self._found:
            self.status.setText(tr("Моделей: {0}. Выберите модель, чтобы создать закладку.", "Models: {0}. Select one to create a bookmark.").format(len(self._found)))
        else:
            self.status.setText(tr("Сервер не вернул ни одной модели. Проверьте модели на сервере или введите ID вручную.",
                                   "The server returned no models. Check the server or enter a model ID manually."))

    def _fill_found(self) -> None:
        row = self.discovered.currentRow()
        if not 0 <= row < len(self._found):
            return
        try:
            cfg = read_plugin_settings()
            if not cfg.enabled or (cfg.host, cfg.port) != self._found_endpoint:
                self.refresh()
                return
        except (ValueError, OSError):
            self.refresh()
            return
        model = self._found[row]
        self.name.setText(model.name)
        self.model.setText(model.model_id)

    def closeEvent(self, event: QCloseEvent | None) -> None:
        self._invalidate_discovery()
        super().closeEvent(event)

    def run(self, cmd: str) -> None:
        try:
            if cmd == "test":
                self.test_chat.emit()
                return
            if cmd == "save":
                cfg = read_plugin_settings()
                if not cfg.enabled or (cfg.host, cfg.port) != self._endpoint:
                    self.refresh()
                    raise ValueError("endpoint changed")
                save_profile(RvcVoiceProfile(self.name.text().strip(), self.model.text().strip() or cfg.model_id, cfg.host, cfg.port))
            else:
                index = self.listing.currentRow()
                if not 0 <= index < len(self.rows):
                    return
                if cmd == "delete":
                    from PyQt6.QtWidgets import QMessageBox
                    if QMessageBox.question(self,tr("Удалить закладку?", "Remove bookmark?"),
                            tr("Удалить закладку «{0}»? Сама модель на сервере останется.", "Remove the bookmark “{0}”? The model on the server will be kept.").format(self.rows[index].name),
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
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
            self.status.setText(tr("Изменения не сохранены. Проверьте название, ID и настройки плагина.",
                                   "Not saved. Check the name, ID and plugin settings."))
        else:
            self.status.setText({
                "save": tr("Закладка сохранена.", "Bookmark saved."),
                "delete": tr("Закладка удалена. Модель осталась на сервере.", "Bookmark removed. The model is still on the server."),
                "use": tr("Голос выбран.", "Voice selected."),
            }[cmd])
