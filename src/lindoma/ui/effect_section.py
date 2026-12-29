"""The settings section of the voice effect."""

from __future__ import annotations

from threading import Thread

from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.voice_effect import (
    ADDRESS,
    MAX_PORT,
    EffectError,
    EffectSettings,
    VoiceModel,
    list_models,
    load_effect_settings,
    save_effect_settings,
)
from lindoma.ui.cards import Card, caption, label
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain
from lindoma.ui.style_state import set_style_state

_SERVER_PAGE = "https://github.com/uziproj/rvc"


class _Request(QObject):
    """Outlives the section, so that a late answer has a receiver."""

    finished = pyqtSignal(list, str)


class EffectSection(QWidget):
    """Sets up the RVC server; the next message uses what is saved."""

    def __init__(self) -> None:
        super().__init__()
        saved = load_effect_settings()
        self.enabled = QCheckBox(tr("Менять голос через RVC", "Change the voice with RVC"))
        self.enabled.setChecked(saved.enabled)
        self.port = QSpinBox()
        self.port.setRange(1, MAX_PORT)
        self.port.setValue(saved.port)
        self.models = QComboBox()
        self.models.setMinimumContentsLength(12)
        self.models.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.models.setPlaceholderText(tr("Сначала найдите модели", "Find the models first"))
        if saved.model_id:
            self._show_models([VoiceModel(saved.model_id, saved.model_name)])
        self.find_button = QPushButton(tr("Найти модели на сервере", "Find models on the server"))
        self.find_button.clicked.connect(self.find_models)
        self.save_button = QPushButton(tr("Сохранить", "Save"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        self.status = plain(label("", "muted"))
        layout = QVBoxLayout(self)
        layout.addWidget(self._effect_card())
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addWidget(self._server_card())
        layout.addStretch()
        self._saved = self._draft()

    def _effect_card(self) -> Card:
        card = Card(tr("Эффект голоса (экспериментально)", "Voice effect (experimental)"))
        what = tr(
            "Готовая речь проходит через модель RVC и звучит другим голосом, в стриме и в "
            "тестовом чате. Если обработка не удалась, сообщение прозвучит без эффекта.",
            "The finished speech goes through an RVC model and gets another voice, in the stream "
            "and in the test chat. If that fails, the message plays without the effect.",
        )
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        rows: tuple[tuple[str, QWidget], ...] = (
            (tr("Порт сервера", "Server port"), self.port),
            (tr("Модель", "Model"), self.models),
        )
        for text, editor in rows:
            form.addRow(caption(text, editor), editor)
        card.body.addWidget(label(what, "muted"))
        card.body.addWidget(self.enabled)
        card.body.addLayout(form)
        card.body.addWidget(self.find_button)
        return card

    def _server_card(self) -> Card:
        card = Card(tr("Нужна отдельная программа", "A separate program is needed"))
        steps = (
            tr(
                "Lindoma не содержит RVC и ничего для него не скачивает. Сервер Simple RVC API "
                "вы ставите сами: ему нужны Python 3.10–3.13 и FFmpeg, "
                "для быстрой работы нужна видеокарта.",
                "Lindoma has no RVC inside and downloads nothing for it. You install the Simple "
                "RVC API server yourself: it needs Python 3.10–3.13 and FFmpeg, "
                "and a graphics card to be fast.",
            ),
            tr(
                "1. Запустите сервер: rvc-api --host {0} --port {1}. "
                "Без --host он открыт всей сети и не спрашивает пароль.",
                "1. Start the server: rvc-api --host {0} --port {1}. "
                "Without --host it is open to the whole network and asks for no password.",
            ).format(ADDRESS, EffectSettings.port),
            tr(
                "2. Откройте http://{0}:{1}/docs и загрузите файл .pth командой "
                "/api/v1/models/load. Это нужно после каждого запуска сервера. Такой файл "
                "может выполнить чужой код: берите модели только у тех, кому доверяете.",
                "2. Open http://{0}:{1}/docs and load a .pth file with "
                "/api/v1/models/load. Repeat it after every start of the server. Such a file "
                "can run foreign code: take models only from people you trust.",
            ).format(ADDRESS, EffectSettings.port),
            tr(
                "3. Найдите модель выше, сохраните и проверьте голос в тестовом чате. "
                "При первой обработке сервер скачивает свои модели из интернета.",
                "3. Find the model above, save and try the voice in the test chat. "
                "On the first run the server downloads its own models from the internet.",
            ),
        )
        for text in steps:
            card.body.addWidget(label(text, "muted"))
        page = QPushButton(tr("Страница Simple RVC API", "Simple RVC API page"))
        page.setToolTip(_SERVER_PAGE)
        page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(_SERVER_PAGE)))
        card.body.addWidget(page)
        return card

    def _show_models(self, models: list[VoiceModel]) -> None:
        chosen = self.models.currentData()
        self.models.clear()
        for model in models:
            self.models.addItem(model.name or model.model_id, model.model_id)
        self.models.setCurrentIndex(max(0, self.models.findData(chosen)) if models else -1)

    def _show(self, text: str, role: str) -> None:
        set_style_state(self.status, "role", role)
        self.status.setText(text)

    def find_models(self) -> None:
        self.find_button.setEnabled(False)
        self._show(tr("Спрашиваю сервер…", "Asking the server…"), "muted")
        port = self.port.value()
        request = _Request()
        request.finished.connect(self._on_found)

        def ask() -> None:
            try:
                request.finished.emit(list_models(port), "")
            except EffectError as exc:
                request.finished.emit([], error_text(exc))

        Thread(target=ask, daemon=True, name="lindoma-effect-models").start()

    def _on_found(self, models: list[VoiceModel], error: str) -> None:
        self.find_button.setEnabled(True)
        if error:
            self._show(error, "error")
            return
        if not models:
            text = tr(
                "Сервер работает, но модели на нём не загружены.",
                "The server runs, but no model is loaded on it.",
            )
            self._show(text, "warning")
            return
        self._show_models(models)
        found = tr("Моделей на сервере: {0}.", "Models on the server: {0}.")
        self._show(found.format(len(models)), "success")

    def _draft(self) -> EffectSettings:
        model_id = str(self.models.currentData() or "")
        return EffectSettings(
            enabled=self.enabled.isChecked(),
            port=self.port.value(),
            model_id=model_id,
            model_name=self.models.currentText() if model_id else "",
        )

    def has_unsaved_changes(self) -> bool:
        return self._draft() != self._saved

    def discard_changes(self) -> None:
        self.enabled.setChecked(self._saved.enabled)
        self.port.setValue(self._saved.port)
        if self._saved.model_id:
            index = self.models.findData(self._saved.model_id)
            if index < 0:
                self._show_models([VoiceModel(self._saved.model_id, self._saved.model_name)])
            else:
                self.models.setItemText(index, self._saved.model_name or self._saved.model_id)
                self.models.setCurrentIndex(index)
        else:
            self.models.setCurrentIndex(-1)
        self._show("", "muted")

    def save(self) -> bool:
        settings = self._draft()
        if settings.enabled and not settings.model_id:
            self._show(tr("Выберите модель.", "Choose a model."), "error")
            return False
        try:
            save_effect_settings(settings)
        except OSError:
            text = tr(
                "Не удалось сохранить. Проверьте файл настроек.",
                "Could not save. Check the settings file.",
            )
            self._show(text, "error")
            return False
        else:
            self._saved = settings
            text = tr(
                "Сохранено. Действует со следующего сообщения.",
                "Saved. Applied from the next message.",
            )
            self._show(text, "success")
            return True
