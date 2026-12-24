"""Simple-mode window - "channel -> voice -> volume -> device -> Start".

Six core widgets - channel field, voice list, volume slider, output-device
dropdown, start/stop button, status line - plus the step-8 recommendation line
and the "Calibrate" button. The output-device dropdown (step A1) lets a streamer
route TTS to a specific device (separate headphones or a VB-Cable input) so OBS
can capture the voice separately from the game; the selection is persisted in
``~/.config/lindoma/settings.json``. All pipeline logic lives in
``lindoma.core.runtime.SimpleModeController``; this window only wires the
widgets to it and marshals status callbacks onto the Qt thread via a
QObject signal bridge. The recommendation line shows the engine picked by
:func:`lindoma.hardware.scanner.current_recommendation` and is refreshed by
the calibrate button, which runs a real measurement in the background.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

from PyQt6.QtCore import QObject, QProcess, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from lindoma.core import audio_devices, twitch_credentials
from lindoma.core.runtime import (
    CURATED_VOICES,
    DEFAULT_VOICE,
    SimpleModeController,
    VoiceOption,
)
from lindoma.core.session_settings import DEFAULT_MASTER_VOLUME, load_session, save_session
from lindoma.hardware import scanner
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.style_state import set_style_state
from lindoma.user_paths import current

_STATUS_ROLES = {"error": "error", "playing": "success", "stopped": "muted"}


class _StatusBridge(QObject):
    """Marshals controller-thread status callbacks onto the Qt thread."""

    status = pyqtSignal(str, str)


class _CalibrateBridge(QObject):
    """Marshals background-calibration results onto the Qt thread."""

    finished = pyqtSignal(str, str, str, str)


TWITCH_SETUP_MODULE = "lindoma.core.setup_twitch"


def twitch_status_text(res) -> str:
    """Twitch status from the resolver result (slice 1D)."""
    if res.source in ("primary", "legacy", "environment", "windows_vault"):
        return "подключено"
    if res.source == "incomplete":
        return ".env неполный: запустите настройку Twitch"
    return "Twitch не настроен"


def twitch_reauth_needed(res) -> bool:
    """Token present but expires_at in the past — re-auth needed."""
    if res.source not in ("primary", "legacy", "environment", "windows_vault"):
        return False
    try:
        exp = float(res.env.get("LINDOMA_TWITCH_EXPIRES_AT") or 0)
    except ValueError:
        return False
    return bool(exp) and time.time() >= exp and not res.env.get("LINDOMA_TWITCH_REFRESH_TOKEN")


class TwitchSetupDialog(QDialog):
    """Modal dialog showing the device code + URL while setup_twitch.py runs.

    The script (``--gui`` mode) emits JSON lines; this dialog renders them:
    device_code -> code/URL + "Открыть браузер", polling -> status line,
    success -> "Готово", error -> the message/stderr.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Настройка Twitch")
        self.setModal(True)
        layout = QVBoxLayout(self)
        self._code_label = QLabel("")
        self._code_label.setObjectName("twitch_code")
        self._code_label.setTextFormat(Qt.TextFormat.PlainText)
        self._code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label = QLabel("Запускаю настройку Twitch…")
        self._status_label.setObjectName("twitch_status")
        self._status_label.setTextFormat(Qt.TextFormat.PlainText)
        self._status_label.setProperty("role", "muted")
        self._status_label.setWordWrap(True)
        self._browser_button = QPushButton("Открыть браузер")
        self._browser_button.setObjectName("twitch_open_browser")
        self._browser_button.clicked.connect(self._open_browser)
        self._browser_button.setEnabled(False)
        self._url = ""
        layout.addWidget(self._code_label)
        layout.addWidget(self._status_label)
        self._dismiss_button = QPushButton("Отмена")
        self._dismiss_button.setObjectName("twitch_dismiss")
        self._dismiss_button.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self._dismiss_button)
        actions.addWidget(self._browser_button)
        self._browser_button.setProperty("role", "accent")
        layout.addLayout(actions)

    def _open_browser(self) -> None:
        if twitch_credentials.is_twitch_activation_url(self._url):
            if not QDesktopServices.openUrl(QUrl(self._url)):
                set_style_state(self._status_label, "role", "warning")
                self._status_label.setText(f"Браузер не открылся — зайди вручную: {self._url}")

    def show_code(self, code: str, url: str) -> None:
        if not twitch_credentials.is_twitch_activation_url(url):
            self._url = ""
            self._code_label.clear()
            self._browser_button.setEnabled(False)
            self.show_error("Неподдерживаемый адрес активации Twitch.")
            return
        self._code_label.setText(f"Код: {code}\n{url}")
        self._url = url
        self._browser_button.setEnabled(True)
        set_style_state(self._status_label, "role", "muted")
        self._status_label.setText("Ожидание авторизации…")

    def show_status(self, message: str) -> None:
        set_style_state(self._status_label, "role", "muted")
        self._status_label.setText(message)

    def show_error(self, message: str) -> None:
        self._url = ""
        self._code_label.clear()
        self._browser_button.setEnabled(False)
        self._dismiss_button.setText("Закрыть")
        set_style_state(self._status_label, "role", "error")
        self._status_label.setText(f"Ошибка: {message}")

    def mark_done(self) -> None:
        self._url = ""
        self._code_label.clear()
        self._dismiss_button.setText("Закрыть")
        set_style_state(self._status_label, "role", "success")
        self._status_label.setText("Готово — учётные данные сохранены.")
        self._browser_button.setEnabled(False)


class SimpleModeWindow(QMainWindow):
    """Simple mode: one window, six core widgets + recommendation/calibrate."""

    master_volume_changed = pyqtSignal(int)

    def __init__(self, controller: SimpleModeController | None = None, *, parent=None) -> None:
        super().__init__(parent)
        self._running = False
        self._known_tuning = {}
        self._missing_device = None
        self._temporary_device_row = -1
        self._closing_after_stop = False
        self._run_number = 0
        self._missing_voice = ""
        self._deferred_voice = None
        self._calibrating = False
        self._setup_busy = False
        self._bridge = _StatusBridge()
        self._bridge.status.connect(self._on_status)
        self._bridge_cal = _CalibrateBridge()
        self._bridge_cal.finished.connect(self._on_calibrate_done)
        if controller is None:
            controller = SimpleModeController(
                on_status=lambda text, kind: self._bridge.status.emit(text, kind),
            )
        self._controller = controller
        if isinstance(controller, SimpleModeController):
            controller.strict_device = True
        self._setup_ui()
        self._restore_session()
        self._on_volume_changed(self._volume_slider.value())

    @property
    def controller(self) -> SimpleModeController:
        """The controller driving playback (slice 1: the queue binds to it)."""
        return self._controller

    # -- UI -----------------------------------------------------------------

    def _setup_ui(self) -> None:
        self.setWindowTitle("Lindoma — простой режим")
        self.resize(600, 680)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 14, 16, 14)

        # 1. Channel field
        self._channel_edit = QLineEdit()
        self._channel_edit.setObjectName("channel")
        self._channel_edit.setPlaceholderText("Канал Twitch (например, olezha611)")
        self._channel_edit.setMaxLength(128)
        self._channel_edit.setToolTip(tooltip("Канал, из которого читать чат"))

        # 1b. Platform switch + YouTube video id/URL field
        self._platform_combo = QComboBox()
        self._platform_combo.setObjectName("platform")
        self._platform_combo.addItem("Twitch", "twitch")
        self._platform_combo.addItem("YouTube", "youtube")
        self._platform_combo.setToolTip(tooltip("Платформа чата"))

        self._video_id_edit = QLineEdit()
        self._video_id_edit.setObjectName("video_id")
        self._video_id_edit.setPlaceholderText("Ссылка или ID YouTube-стрима")
        self._video_id_edit.setToolTip(tooltip("Ссылка на YouTube-стрим или его video id"))
        self._video_id_edit.setEnabled(False)
        self._video_id_edit.setMaxLength(2048)
        self._platform_combo.currentIndexChanged.connect(self._on_platform_changed)

        # 2. Voice list (dynamic: all Edge + installed Piper; curated fallback)
        self._voice_list = QListWidget()
        self._voice_list.setObjectName("voice_list")

        # 2b. Per-voice tuning (slice 1): volume/speed for the selected voice,
        # persisted in settings.json, applied at synth/playback.
        self._loading_tuning = False
        self._voice_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._voice_volume_slider.setObjectName("voice_volume")
        self._voice_volume_slider.setRange(0, 100)
        self._voice_volume_slider.setValue(100)
        self._voice_volume_slider.setToolTip(tooltip("Громкость выбранного голоса (0–100%)"))
        self._voice_volume_slider.valueChanged.connect(self._on_voice_volume_changed)

        self._voice_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self._voice_speed_slider.setObjectName("voice_speed")
        self._voice_speed_slider.setRange(50, 200)
        self._voice_speed_slider.setValue(100)
        self._voice_speed_slider.setToolTip(tooltip("Скорость речи выбранного голоса (50–200%)"))
        self._voice_speed_slider.valueChanged.connect(self._on_voice_speed_changed)

        self._twitch_button = QPushButton("Настроить Twitch")
        self._twitch_button.setObjectName("configure_twitch")
        self._twitch_button.setToolTip(
            tooltip(
                "Настроить Twitch-токен через Device Code Flow "
                "(запускает scripts/setup_twitch.py в фоне)"
            )
        )
        self._twitch_button.clicked.connect(self._on_configure_twitch)

        # Selection drives which voice the tuning sliders edit.
        self._voice_list.currentRowChanged.connect(self._on_voice_selection_changed)

        # 3. Volume slider
        self._volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._volume_slider.setObjectName("volume")
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setValue(DEFAULT_MASTER_VOLUME)
        self._volume_slider.setToolTip(tooltip("Громкость воспроизведения"))
        self._volume_slider.valueChanged.connect(self._on_volume_changed)

        # 4. Output device dropdown (step A1 — stream audio routing)
        self._device_label = QLabel("Устройство вывода")
        self._device_label.setObjectName("device_label")
        self._device_combo = QComboBox()
        self._device_combo.setObjectName("output_device")
        self._device_combo.setToolTip(
            tooltip(
                "Куда воспроизводить TTS: системное устройство по умолчанию, "
                "отдельные наушники или VB-Cable для захвата в OBS"
            )
        )
        self._populate_devices()
        self._device_combo.currentIndexChanged.connect(self._device_changed)
        preview_controller().set_device(self._selected_device())

        # 5. Start/stop button
        self._start_button = QPushButton("Старт")
        self._start_button.setObjectName("start_stop")
        self._start_button.setToolTip(tooltip("Запустить/остановить озвучку чата"))
        self._start_button.clicked.connect(self._on_start_stop)

        # 6. Status line
        self._status_label = plain(QLabel("Готов. Укажите канал и нажмите «Старт»."))
        self._status_label.setObjectName("status")
        self._status_label.setWordWrap(True)

        # 7. Recommendation line + calibrate button (step 8)
        self._rec_label = plain(QLabel(""))
        self._rec_label.setObjectName("recommendation")
        self._rec_label.setWordWrap(True)
        self._calibrate_button = QPushButton("Калибровать")
        self._rec_label.setToolTip(
            "Калибровка сравнивает только Piper и доступный Edge; не оценивает Silero или Kokoro."
        )
        self._calibrate_button.setObjectName("calibrate")
        self._calibrate_button.setToolTip(
            tooltip("Сравнить Piper и Edge (если доступен интернет). Выбранный голос не изменится.")
        )
        self._calibrate_button.clicked.connect(self._on_calibrate)
        rec_row = QHBoxLayout()
        rec_row.setSpacing(8)
        rec_row.addWidget(self._rec_label, 1)
        rec_row.addWidget(self._calibrate_button, 0)
        self._apply_rec = QPushButton("Применить рекомендацию")
        self._apply_rec.clicked.connect(self._apply_recommendation)
        rec_row.addWidget(self._apply_rec, 0)

        def section(title):
            card = QFrame()
            card.setProperty("role", "card")
            body = QVBoxLayout(card)
            body.setContentsMargins(14, 12, 14, 12)
            body.setSpacing(6)
            heading = QLabel(title)
            heading.setProperty("role", "heading")
            body.addWidget(heading)
            layout.addWidget(card)
            return body

        def caption(body, text, control):
            label = QLabel(text)
            label.setProperty("role", "muted")
            label.setBuddy(control)
            control.setAccessibleName(text)
            body.addWidget(label)
            return label

        source = section("Источник чата")
        source.addWidget(self._platform_combo)
        self._platform_combo.setAccessibleName("Платформа чата")
        self._target_label = caption(source, "Канал Twitch", self._channel_edit)
        self._video_id_edit.setAccessibleName("Ссылка или ID YouTube-эфира")
        source.addWidget(self._channel_edit)
        source.addWidget(self._video_id_edit)
        self._auth_label = plain(QLabel())
        self._auth_label.setProperty("role", "muted")
        self._auth_label.setWordWrap(True)
        auth = QHBoxLayout()
        auth.addWidget(self._auth_label, 1)
        auth.addWidget(self._twitch_button)
        source.addLayout(auth)
        self._channel_edit.textChanged.connect(self._sync_controls)
        self._video_id_edit.textChanged.connect(self._sync_controls)
        for edit in (self._channel_edit, self._video_id_edit):
            edit.returnPressed.connect(self._start_button.click)

        voice = section("Голос")
        self._voice_list.setAccessibleName("Голос для озвучки чата")
        self._voice_list.setMinimumHeight(84)
        self._voice_list.setMaximumHeight(150)
        voice.addWidget(self._voice_list)
        self._voice_hint = plain(QLabel())
        self._voice_hint.setProperty("role", "muted")
        self._voice_hint.setWordWrap(True)
        voice.addWidget(self._voice_hint)
        self._voice_vol_caption = caption(voice, "Громкость голоса", self._voice_volume_slider)
        voice.addWidget(self._voice_volume_slider)
        self._speed_caption = caption(voice, "Скорость речи", self._voice_speed_slider)
        voice.addWidget(self._voice_speed_slider)

        output = section("Звук")
        self._master_caption = caption(output, "Общая громкость", self._volume_slider)
        output.addWidget(self._volume_slider)
        self._device_label.setProperty("role", "muted")
        self._device_label.setBuddy(self._device_combo)
        self._device_combo.setAccessibleName("Устройство вывода")
        output.addWidget(self._device_label)
        output.addWidget(self._device_combo)

        layout.addLayout(rec_row)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.viewport().setProperty("role", "surface")
        central.setProperty("role", "surface")
        scroll.setWidget(central)
        # Keep Start/Stop and the current status visible on short displays.
        root = QWidget()
        root.setProperty("role", "surface")
        shell = QVBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.addWidget(scroll, 1)
        footer = QVBoxLayout()
        footer.setContentsMargins(16, 4, 16, 12)
        footer.addWidget(self._status_label)
        self._start_button.setProperty("role", "accent")
        footer.addWidget(self._start_button)
        shell.addLayout(footer)
        self.setCentralWidget(root)
        self._populate_voices()
        self._on_platform_changed(self._platform_combo.currentIndex())
        self._update_tuning_captions()
        self._refresh_twitch_status()
        self._refresh_recommendation()

    def _restore_session(self) -> None:
        """Bring back the previous channel, platform, voice and master volume."""
        saved = load_session()
        self._channel_edit.setText(saved.channel)
        self._video_id_edit.setText(saved.video_id)
        self._platform_combo.setCurrentIndex(self._platform_combo.findData(saved.platform))
        self._volume_slider.setValue(saved.master_volume)
        # The saved voice may appear later: after a catalog refresh or a download.
        self._missing_voice = saved.voice_id
        self._populate_voices()
        self._voice_list.currentRowChanged.connect(self._forget_missing_voice)
        self._voice_list.itemClicked.connect(self._forget_missing_voice)

    def _save_session(self) -> None:
        changes = {
            "platform": self._platform_combo.currentData(),
            "channel": self._channel_edit.text().strip(),
            "video_id": self._video_id_edit.text().strip(),
            "master_volume": self._volume_slider.value(),
        }
        # While the saved voice is missing, its stand-in must not replace it.
        if self._voice_list.currentItem() is not None and not self._missing_voice:
            changes["voice_id"] = self._selected_voice_id()
        save_session(**changes)

    def _select_default_voice(self) -> None:
        for row in range(self._voice_list.count()):
            item = self._voice_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == DEFAULT_VOICE:
                self._voice_list.setCurrentRow(row)
                return

    def _populate_voices(self) -> None:
        """Fill the voice dropdown from the controller, falling back to curated.

        The controller exposes every Edge voice plus the Piper voices already in
        the local cache (``SimpleModeController.list_voices``). A test double or
        any controller without that method falls back to the curated set so the
        window stays usable and the existing dropdown tests keep passing.
        """
        options: list[VoiceOption] = []
        try:
            result = self._controller.list_voices()
        except Exception:  # noqa: BLE001 - dropdown must stay usable
            result = None
        if isinstance(result, list):
            options = [o for o in result if isinstance(o, VoiceOption)]
        if not options:
            options = list(CURATED_VOICES)
        # A running session keeps showing the voice it speaks with.
        missing = "" if self._running else self._missing_voice
        previous = missing or self._selected_voice_id()
        blocked = self._voice_list.blockSignals(True)
        self._voice_list.clear()
        for option in options:
            item = QListWidgetItem(option.label)
            item.setData(Qt.ItemDataRole.UserRole, option.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, option.engine)
            item.setToolTip(tooltip(option.id))
            self._voice_list.addItem(item)
        match = next(
            (
                i
                for i in range(self._voice_list.count())
                if self._voice_list.item(i).data(Qt.ItemDataRole.UserRole) == previous
            ),
            None,
        )
        if match is not None:
            self._voice_list.setCurrentRow(match)
            if missing:
                self._missing_voice = ""
        else:
            self._select_default_voice()
        self._voice_list.blockSignals(blocked)
        self._on_voice_selection_changed(self._voice_list.currentRow())

    def _forget_missing_voice(self, _choice: object) -> None:
        """Stop waiting for the saved voice: the user chose another one."""
        self._missing_voice = ""

    def set_voice_registry(self, registry) -> None:
        bind = getattr(self._controller, "set_voice_registry", None)
        if callable(bind):
            bind(registry)
            self.refresh_voices()

    def refresh_voices(self) -> None:
        """Re-read the voice list — MainWindow calls this when the catalog
        finishes installing a voice, so the dropdown picks it up.
        """
        self._populate_voices()

    def select_voice(self, voice_id: str) -> bool:
        """Select a voice in the dropdown by id — the catalog's Selected button
        calls this through MainWindow. Only the current selection changes; the
        dropdown structure is left untouched.
        """
        if not any(
            self._voice_list.item(i).data(Qt.ItemDataRole.UserRole) == voice_id
            for i in range(self._voice_list.count())
        ):
            self.refresh_voices()
        for row in range(self._voice_list.count()):
            item = self._voice_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == voice_id:
                if self._running:
                    self._deferred_voice = voice_id
                    self._on_status("Новый голос выбран для следующего запуска.", "info")
                else:
                    self._voice_list.setCurrentRow(row)
                    self._missing_voice = ""
                return True
        self._on_status("Этот голос недоступен. Текущий голос не изменён.", "error")
        return False

    def _populate_devices(self) -> None:
        """Fill the output-device dropdown and restore the saved selection."""
        self._device_combo.clear()
        self._device_combo.addItem(audio_devices.DEFAULT_DEVICE_LABEL, None)
        try:
            devices = audio_devices.list_output_devices()
        except Exception:  # noqa: BLE001 — no audio backend; default only
            devices = []
        for device in devices:
            self._device_combo.addItem(device.name, device.name)
        saved = audio_devices.load_output_device()
        if saved:
            idx = self._device_combo.findData(saved)
            if idx < 0:
                self._missing_device = saved
                self._device_combo.addItem(
                    "Системный выход временно (сохранить прежнее устройство)", None
                )
                self._temporary_device_row = self._device_combo.count() - 1
                self._device_combo.addItem(f"Недоступно: {saved} (выберите другой выход)", saved)
                idx = self._device_combo.count() - 1
            self._device_combo.setCurrentIndex(idx)

    def _device_changed(self, *_):
        preview_controller().set_device(self._selected_device())
        self._sync_controls()

    def _selected_device(self) -> str | None:
        """Return the selected output device name, or None for system default."""
        data = self._device_combo.currentData()
        return str(data) if data else None

    # -- recommendation / calibration (step 8) -------------------------------

    def _refresh_recommendation(self) -> None:
        """Show the stored (or default) engine recommendation."""
        engine, reason = scanner.current_recommendation()
        self._recommended = engine
        self._rec_label.setText(f"рекомендовано: {engine} ({reason})")

    def _apply_recommendation(self):
        if self._running or self._calibrating:
            return
        engine = self._recommended
        items = (self._voice_list.item(i) for i in range(self._voice_list.count()))
        choices = [
            item.data(Qt.ItemDataRole.UserRole)
            for item in items
            if item.data(Qt.ItemDataRole.UserRole + 1) == engine
        ]
        choice = next(
            (o for o in choices if o in (DEFAULT_VOICE, "ru-RU-SvetlanaNeural")),
            next(iter(choices), None),
        )
        if choice and self.select_voice(choice):
            return
        self._on_status("Нет доступного голоса рекомендованного движка. Откройте каталог.", "info")

    def _on_calibrate(self) -> None:
        """Run a real calibration in the background, then update the default."""
        if self._running or self._calibrating:
            return
        self._calibrating = True
        self._sync_controls()
        previous_rec = self._rec_label.text()
        self._status_label.setText("Калибрую движки…")
        set_style_state(self._status_label, "role", "muted")

        def _work() -> None:
            try:
                cal = scanner.calibrate()
                engine, reason = cal.recommended_engine, cal.reason
                self._bridge_cal.finished.emit(
                    f"рекомендовано: {engine} ({reason})",
                    f"Калибровка завершена: {engine} — {reason}",
                    "stopped",
                    engine,
                )
            except Exception as exc:  # noqa: BLE001 — surfaced in the status line
                self._bridge_cal.finished.emit(
                    previous_rec,
                    f"Калибровка не удалась: {exc}",
                    "error",
                    "",
                )

        threading.Thread(target=_work, daemon=True).start()

    def _on_calibrate_done(
        self, rec_text: str, status_text: str, kind: str, engine: str = ""
    ) -> None:
        if engine:
            self._recommended = engine
        self._rec_label.setText(rec_text)
        self._calibrating = False
        self._sync_controls()
        self._on_status(status_text, "info" if kind == "stopped" else kind)

    # -- Twitch setup button (GUI device-code flow) ---------------------------

    def _on_configure_twitch(self) -> None:
        """Run the packaged Twitch setup module without blocking the GUI."""
        if self._running:
            self._on_status("Остановите чтение чата перед настройкой Twitch.", "info")
            return
        from lindoma.core.env import resolve_twitch_env

        if not self._twitch_button.isEnabled():
            return
        try:
            credentials = resolve_twitch_env()
        except (OSError, UnicodeError):
            self._on_status("Не удалось открыть хранилище Twitch.", "error")
            return
        if credentials.source == "environment":
            self._on_status(
                "Twitch настроен через переменные окружения. Уберите этот набор перед сменой способа входа.",
                "info",
            )
            return
        client_id = credentials.client_id or os.environ.get("LINDOMA_TWITCH_CLIENT_ID", "")
        if not client_id.strip():
            client_id, accepted = QInputDialog.getText(
                self,
                "Настройка Twitch",
                "Client ID публичного приложения Twitch (dev.twitch.tv/console/apps):",
            )
            if not accepted or not client_id.strip():
                return
        self._setup_busy = True
        self._sync_controls()
        self._twitch_dialog = TwitchSetupDialog(self)
        self._twitch_process = QProcess(self)
        process = self._twitch_process
        process.setProgram(sys.executable or "python")
        process.setArguments(
            [
                "-m",
                TWITCH_SETUP_MODULE,
                "--gui",
                "--env-file",
                str(current().env_file),
                "--client-id",
                client_id.strip(),
            ]
        )
        self._twitch_stdout_buffer = b""
        self._twitch_error_shown = False
        self._twitch_success_seen = False
        self._twitch_bad_protocol = False
        process.readyReadStandardOutput.connect(self._on_twitch_stdout)
        process.readyReadStandardError.connect(self._on_twitch_stderr)
        process.finished.connect(self._on_twitch_finished)
        process.errorOccurred.connect(self._on_twitch_process_error)
        self._twitch_dialog.rejected.connect(self._cancel_twitch_setup)
        process.start()
        self._twitch_dialog.show()

    def _cancel_twitch_setup(self) -> None:
        process = self._twitch_process
        if process.state() != QProcess.ProcessState.NotRunning:
            self._twitch_error_shown = True
            process.terminate()
            QTimer.singleShot(1000, process.kill)

    def _on_twitch_process_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._twitch_error_shown = True
            self._twitch_dialog.show_error("Не удалось запустить настройку Twitch.")
            self._setup_busy = False
            self._sync_controls()

    def _on_twitch_stdout(self) -> None:
        # Our helper emits tiny ASCII-safe JSON lines. Reject a noisy or broken
        # child before retaining unbounded data; never echo child-supplied errors.
        proc = self._twitch_process
        chunk = bytes(proc.read(16385) if hasattr(proc, "read") else proc.readAllStandardOutput())
        if self._twitch_bad_protocol:
            return
        if len(self._twitch_stdout_buffer) + len(chunk) > 16384:
            self._twitch_stdout_buffer = b""
            self._twitch_bad_protocol = self._twitch_error_shown = True
            self._twitch_dialog.show_error("Некорректный ответ программы настройки.")
            if hasattr(proc, "kill"):
                proc.kill()
            return
        self._twitch_stdout_buffer += chunk
        lines = self._twitch_stdout_buffer.split(b"\n")
        self._twitch_stdout_buffer = lines.pop()
        for raw in lines:
            if self._twitch_error_shown:
                return
            line = raw.decode("utf-8", errors="replace")
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "device_code":
                self._twitch_dialog.show_code(str(event.get("code", "")), str(event.get("url", "")))
            elif kind == "polling":
                self._twitch_dialog.show_status("Ожидание авторизации…")
            elif kind == "success":
                self._twitch_success_seen = True
                self._twitch_dialog.show_status("Проверяю сохранение учётных данных…")
            elif kind == "error":
                self._twitch_error_shown = True
                message = str(event.get("message", ""))
                self._twitch_dialog.show_error(
                    "Timeout: код больше не действует."
                    if message.startswith("Timeout")
                    else "Настройка не завершена. Проверьте Client ID и повторите вход."
                )

    def _on_twitch_stderr(self) -> None:
        # Child exceptions can contain request data; never display raw stderr.
        self._twitch_process.readAllStandardError()

    def _on_twitch_finished(self, exit_code: int, _status) -> None:
        self._on_twitch_stdout()
        self._on_twitch_stderr()
        self._setup_busy = False
        self._sync_controls()
        if self._twitch_error_shown:
            return
        if exit_code != 0:
            self._twitch_dialog.show_error(f"Настройка завершилась с кодом {exit_code}.")
            return
        try:
            token = self._reload_twitch_token() if self._twitch_success_seen else None
            self._refresh_twitch_status()
        except (OSError, UnicodeError):
            token = None
        if not isinstance(token, str) or not token.strip():
            self._twitch_dialog.show_error("Не удалось подтвердить сохранение учётных данных.")
            return
        self._twitch_dialog.mark_done()

    def _reload_twitch_token(self) -> str | None:
        """Token from the resolver (same file the resolver chose); not from os.environ."""
        from lindoma.core.env import resolve_twitch_env

        return resolve_twitch_env().token

    def _refresh_twitch_status(self) -> None:
        """Status line: connected / incomplete / not set up / reauth."""
        from lindoma.core.env import resolve_twitch_env

        try:
            res = resolve_twitch_env()
        except (OSError, UnicodeError):
            self._auth_label.setText("Хранилище Twitch недоступно.")
            return
        if twitch_reauth_needed(res):
            self._auth_label.setText("Требуется повторная авторизация Twitch")
        else:
            self._auth_label.setText(
                "Вход в Twitch настроен"
                if twitch_status_text(res) == "подключено"
                else twitch_status_text(res)
            )

    # -- wiring ---------------------------------------------------------------

    def _selected_voice_id(self) -> str:
        item = self._voice_list.currentItem()
        if item is not None:
            voice_id = item.data(Qt.ItemDataRole.UserRole)
            if voice_id:
                return str(voice_id)
        return DEFAULT_VOICE

    def reflect_master_volume(self, value: int) -> None:
        """Mirror an external change after the queue panel updated the controller."""
        previous = self._volume_slider.blockSignals(True)
        try:
            self._volume_slider.setValue(value)
        finally:
            self._volume_slider.blockSignals(previous)
        preview_controller().set_gain(value / 100.0)
        self._update_tuning_captions()

    def _on_volume_changed(self, value: int) -> None:
        preview_controller().set_gain(value / 100.0)
        self._controller.set_volume(value / 100.0)
        self._update_tuning_captions()
        self.master_volume_changed.emit(value)

    # -- per-voice tuning (slice 1) -------------------------------------------

    def _on_voice_selection_changed(self, _row: int) -> None:
        """Load the saved per-voice tuning for the newly selected voice."""
        item = self._voice_list.currentItem()
        self._voice_hint.setText(
            "Выбран: " + item.text()
            if item is not None
            else "По умолчанию: Ирина (Piper). При первом запуске потребуется модель."
        )
        self._load_voice_tuning(self._selected_voice_id())

    def _load_voice_tuning(self, voice_id: str) -> None:
        try:
            tuning = self._controller.voice_tuning(voice_id)
            volume = int(round(float(tuning.volume) * 100))
            speed = int(round(float(tuning.speed) * 100))
            self._known_tuning[voice_id] = (volume, speed)
        except Exception:  # noqa: BLE001 — test doubles lack the method
            volume, speed = self._known_tuning.get(voice_id, (100, 100))
        self._loading_tuning = True
        self._voice_volume_slider.setValue(volume)
        self._voice_speed_slider.setValue(speed)
        self._loading_tuning = False
        self._update_tuning_captions()

    def _on_voice_volume_changed(self, value: int) -> None:
        if self._loading_tuning:
            return
        self._update_tuning_captions()
        self._save_voice_tuning(value / 100.0, self._voice_speed_slider.value() / 100.0)

    def _on_voice_speed_changed(self, value: int) -> None:
        if self._loading_tuning:
            return
        self._update_tuning_captions()
        self._save_voice_tuning(self._voice_volume_slider.value() / 100.0, value / 100.0)

    def _save_voice_tuning(self, volume: float, speed: float) -> None:
        try:
            voice_id = self._selected_voice_id()
            self._controller.set_voice_tuning(voice_id, volume, speed)
            self._known_tuning[voice_id] = (round(volume * 100), round(speed * 100))
        except (OSError, ValueError):
            self._load_voice_tuning(self._selected_voice_id())
            self._on_status("Настройки голоса не сохранены. Показаны прежние значения.", "error")

    def _update_tuning_captions(self):
        self._voice_vol_caption.setText(f"Громкость голоса: {self._voice_volume_slider.value()}%")
        self._speed_caption.setText(f"Скорость речи: {self._voice_speed_slider.value()}%")
        self._master_caption.setText(f"Общая громкость: {self._volume_slider.value()}%")

    def _sync_controls(self, *_):
        idle = not self._running
        youtube = self._platform_combo.currentData() == "youtube"
        target = self._video_id_edit if youtube else self._channel_edit
        self._channel_edit.setEnabled(idle and not youtube)
        self._video_id_edit.setEnabled(idle and youtube)
        self._start_button.setEnabled(
            (not idle and self._start_button.text() != "Остановка…")
            or (
                idle
                and bool(target.text().strip().lstrip("#").strip())
                and not self._setup_busy
                and not self._calibrating
                and not (self._missing_device and self._selected_device() == self._missing_device)
            )
        )
        self._twitch_button.setEnabled(
            idle and not self._setup_busy and not youtube and not self._calibrating
        )
        self._calibrate_button.setEnabled(idle and not self._calibrating and not self._setup_busy)
        self._apply_rec.setEnabled(idle and not self._calibrating and not self._setup_busy)
        for widget in (self._platform_combo, self._voice_list, self._device_combo):
            widget.setEnabled(idle)

    def _on_platform_changed(self, index: int) -> None:
        is_youtube = self._platform_combo.currentData() == "youtube"
        self._channel_edit.setVisible(not is_youtube)
        self._video_id_edit.setVisible(is_youtube)
        self._auth_label.setVisible(not is_youtube)
        self._twitch_button.setVisible(not is_youtube)
        self._target_label.setText("Ссылка или ID YouTube-эфира" if is_youtube else "Канал Twitch")
        self._target_label.setBuddy(self._video_id_edit if is_youtube else self._channel_edit)
        self._sync_controls()

    def _on_start_stop(self) -> None:
        if not self._running:
            platform = self._platform_combo.currentData()
            if platform == "youtube":
                target = self._video_id_edit.text().strip()
            else:
                target = self._channel_edit.text().strip()
            voice_id = self._selected_voice_id()
            device = self._selected_device()
            if self._missing_device and device == self._missing_device:
                self._on_status("Выберите доступное устройство вывода.", "error")
                return
            if preview_controller().set_streaming(True) is False:
                preview_controller().set_streaming(False)
                self._on_status(
                    "Останавливаю прослушивание. Через мгновение нажмите Старт ещё раз.", "info"
                )
                return
            try:
                self._controller.start(target, voice_id, device=device, platform=platform)
            except Exception as exc:
                preview_controller().set_streaming(False)
                self._on_status(f"Не удалось запустить: {exc}", "error")
                return
            self._running = True
            self._run_number += 1
            self._start_button.setText("Стоп")
            self._sync_controls()
            self._on_status("Подключаемся к чату…", "info")
            try:
                if self._device_combo.currentIndex() != self._temporary_device_row:
                    audio_devices.save_output_device(device or "")
                self._save_session()
            except OSError:
                self._on_status("Озвучка запущена; настройки не удалось сохранить.", "info")
        else:
            self._stop_without_blocking_ui()

    def _stop_without_blocking_ui(self) -> None:
        self._start_button.setEnabled(False)
        self._start_button.setText("Остановка…")
        self._controller.stop(timeout=0)
        self._finish_after_stop(self._run_number)

    def _finish_after_stop(self, run_number: int) -> None:
        if not self._running or run_number != self._run_number:
            return
        if self._controller.running:
            QTimer.singleShot(50, lambda: self._finish_after_stop(run_number))
            return
        self._running = False
        preview_controller().set_streaming(False)
        self._start_button.setText("Старт")
        self._platform_combo.setEnabled(True)
        self._on_platform_changed(self._platform_combo.currentIndex())
        if self._deferred_voice is not None:
            vid, self._deferred_voice = self._deferred_voice, None
            self.select_voice(vid)
        if self._closing_after_stop:
            self._closing_after_stop = False
            QTimer.singleShot(0, self.close)

    def _on_status(self, text: str, kind: str) -> None:
        self._status_label.setText(text)
        set_style_state(self._status_label, "role", _STATUS_ROLES.get(kind, "normal"))
        if kind == "stopped" and self._running:
            self._finish_after_stop(self._run_number)

    # -- lifecycle ------------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt naming
        if hasattr(self, "_twitch_process"):
            self._cancel_twitch_setup()
        if self._running:
            self._closing_after_stop = True
            self._stop_without_blocking_ui()
            if self._running:
                event.ignore()
                return
        try:
            self._save_session()
        except OSError:
            pass  # An unwritable profile must not keep the window open.
        super().closeEvent(event)
