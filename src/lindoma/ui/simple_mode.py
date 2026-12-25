"""The session: chat source, voice, audio output and the start button.

The window works on its own or inside the stream page of the main window. The pipeline
itself lives in :class:`lindoma.core.runtime.SimpleModeController`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma.core.runtime import SimpleModeController
from lindoma.core.session_settings import load_session, save_session
from lindoma.ui.audio_section import AudioSection
from lindoma.ui.calibration import CalibrationPanel
from lindoma.ui.cards import Card, caption, label, name_widget
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.style_state import set_style_state
from lindoma.ui.twitch_setup import (
    TwitchAccount,
    TwitchSetupDialog,
    twitch_reauth_needed,
    twitch_status_text,
)
from lindoma.ui.voice_section import VoiceSection
from lindoma.ui.window_geometry import fit_initial

if TYPE_CHECKING:
    from PyQt6.QtGui import QCloseEvent

    from lindoma.voices.registry import VoiceRegistry

__all__ = [
    "SimpleModeWindow",
    "TwitchSetupDialog",
    "twitch_reauth_needed",
    "twitch_status_text",
]

_STATUS_ROLES = {"error": "error", "playing": "success", "stopped": "muted"}
_STOP_POLL_MS = 50
_CHANNEL_LENGTH = 128
_LINK_LENGTH = 2048


class _StatusBridge(QObject):
    """Marshals controller-thread status callbacks onto the Qt thread."""

    status = pyqtSignal(str, str)


class _TakesRegistry(Protocol):
    def set_voice_registry(self, registry: VoiceRegistry) -> None: ...


class SimpleModeWindow(QMainWindow):
    """Owns the controller of a session and the cards that set it up."""

    master_volume_changed = pyqtSignal(int)
    catalog_requested = pyqtSignal()
    # Text and kind of every status of the controller.
    status_changed = pyqtSignal(str, str)

    def __init__(
        self,
        controller: SimpleModeController | None = None,
        *,
        registry: VoiceRegistry | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._running = False
        self._stopping = False
        self._closing_after_stop = False
        self._run_number = 0
        self._deferred_voice = ""
        self._bridge = _StatusBridge()
        self._bridge.status.connect(self._on_status)
        self._bridge.status.connect(self.status_changed)
        self._controller = controller or SimpleModeController(on_status=self._bridge.status.emit)
        self._controller.strict_device = True
        self._controller.describe_error = error_text
        if registry is not None:
            cast("_TakesRegistry", self._controller).set_voice_registry(registry)
        self.voice = VoiceSection(self._controller)
        self.audio = AudioSection()
        self.calibration = CalibrationPanel()
        self.twitch = TwitchAccount()
        self._create_controls()
        self._setup_ui()
        self._connect_sections()
        self.twitch.refresh()
        self._restore_session()
        self._on_volume_changed(self._volume_slider.value())

    @property
    def controller(self) -> SimpleModeController:
        """The controller driving playback; the queue panel binds to it."""
        return self._controller

    @property
    def running(self) -> bool:
        return self._running

    @property
    def platform(self) -> str:
        return str(self._platform_combo.currentData())

    # -- widgets -------------------------------------------------------------

    def _create_controls(self) -> None:
        self._platform_combo = QComboBox()
        name_widget(self._platform_combo, "platform")
        self._platform_combo.addItem("Twitch", "twitch")
        self._platform_combo.addItem("YouTube", "youtube")
        self._platform_combo.setAccessibleName(tr("Платформа чата", "Chat platform"))
        self._channel_edit = QLineEdit()
        name_widget(self._channel_edit, "channel")
        self._channel_edit.setMaxLength(_CHANNEL_LENGTH)
        self._channel_edit.setPlaceholderText(tr("Например, olezha611", "For example, olezha611"))
        self._video_id_edit = QLineEdit()
        name_widget(self._video_id_edit, "video_id")
        self._video_id_edit.setMaxLength(_LINK_LENGTH)
        self._video_id_edit.setPlaceholderText(
            tr("Ссылка на эфир или его ID", "Stream link or its ID")
        )
        self._start_button = QPushButton(tr("Старт", "Start"))
        name_widget(self._start_button, "start_stop")
        self._start_button.setProperty("role", "accent")
        self._start_button.setToolTip(
            tooltip(tr("Запустить или остановить озвучку чата", "Start or stop reading the chat"))
        )
        self._status_label = plain(
            label(
                tr(
                    "Готов. Укажите канал и нажмите «Старт».",
                    "Ready. Enter a channel and press Start.",
                ),
                "normal",
            )
        )
        name_widget(self._status_label, "status")
        self.warning = plain(label("", "warning"))
        self.warning.hide()
        # The controls of the cards that the session reads or locks.
        self._voice_list = self.voice.list
        self._voice_volume_slider = self.voice.volume
        self._voice_speed_slider = self.voice.speed
        self._voice_vol_caption = self.voice.volume_caption
        self._speed_caption = self.voice.speed_caption
        self._volume_slider = self.audio.volume
        self._master_caption = self.audio.volume_caption
        self._device_combo = self.audio.devices
        self._twitch_button = self.twitch.button
        self._rec_label = self.calibration.text
        self._calibrate_button = self.calibration.start_button
        self._apply_rec = self.calibration.apply_button

    def _setup_ui(self) -> None:
        self.setWindowTitle(tr("Lindoma — простой режим", "Lindoma — simple mode"))
        fit_initial(self, 600, 680)
        page = QWidget()
        page.setProperty("role", "surface")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)
        for section in (self._source_card(), self.voice, self.audio, self.calibration):
            layout.addWidget(section)
        layout.addStretch()
        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setWidget(page)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        bar = self._scroll.verticalScrollBar()
        bar_width = bar.sizeHint().width() if bar is not None else 0
        self._scroll.setMinimumWidth(page.minimumSizeHint().width() + bar_width)
        # Start and the status stay outside the scroll area, visible on short screens.
        root = QWidget()
        root.setProperty("role", "surface")
        self._shell = QVBoxLayout(root)
        self._shell.addWidget(self._scroll, 1)
        self._shell.addWidget(self._status_label)
        self._shell.addWidget(self.warning)
        self._shell.addWidget(self._start_button)
        self.setCentralWidget(root)

    def _source_card(self) -> Card:
        card = Card(tr("Источник чата", "Chat source"))
        self._target_label = caption(tr("Канал Twitch", "Twitch channel"), self._channel_edit)
        self._video_id_edit.setAccessibleName(
            tr("Ссылка или ID YouTube-эфира", "YouTube stream link or ID")
        )
        row = QHBoxLayout()
        row.addWidget(self._platform_combo)
        row.addWidget(self._channel_edit, 1)
        row.addWidget(self._video_id_edit, 1)
        card.body.addWidget(self._target_label)
        card.body.addLayout(row)
        card.body.addWidget(self.twitch)
        return card

    def _connect_sections(self) -> None:
        self._platform_combo.currentIndexChanged.connect(self._on_platform_changed)
        for edit in (self._channel_edit, self._video_id_edit):
            edit.textChanged.connect(self._sync_controls)
            edit.returnPressed.connect(self._start_button.click)
        self._start_button.clicked.connect(self._on_start_stop)
        self.voice.notice.connect(self._on_status)
        self.voice.catalog_requested.connect(self.catalog_requested)
        self.audio.volume_changed.connect(self._on_volume_changed)
        self.audio.device_changed.connect(self._sync_controls)
        self.calibration.notice.connect(self._on_status)
        self.calibration.busy_changed.connect(self._sync_controls)
        self.calibration.apply_requested.connect(self._apply_recommendation)
        self.twitch.notice.connect(self._on_status)
        self.twitch.busy_changed.connect(self._sync_controls)

    def embed(self) -> None:
        """Turn the window into a part of the stream page, which has its own volume slider."""
        self.setWindowFlags(Qt.WindowType.Widget)
        self._shell.setContentsMargins(0, 0, 8, 0)
        self.audio.hide_volume()

    # -- navigation from other pages -----------------------------------------

    def _show_control(self, control: QWidget) -> None:
        self._scroll.ensureWidgetVisible(control, 0, 16)
        control.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_youtube(self) -> None:
        if not self._running:
            self._platform_combo.setCurrentIndex(self._platform_combo.findData("youtube"))
        self._show_control(self._video_id_edit)

    def show_audio(self) -> None:
        self._show_control(self._device_combo)

    # -- saved session -------------------------------------------------------

    def _restore_session(self) -> None:
        saved = load_session()
        self._channel_edit.setText(saved.channel)
        self._video_id_edit.setText(saved.video_id)
        self._platform_combo.setCurrentIndex(self._platform_combo.findData(saved.platform))
        self._volume_slider.setValue(saved.master_volume)
        self.voice.missing = saved.voice_id
        self.voice.refresh()
        self._on_platform_changed()

    def _save_session(self) -> None:
        changes: dict[str, str | int] = {
            "platform": self.platform,
            "channel": self._channel_edit.text().strip(),
            "video_id": self._video_id_edit.text().strip(),
            "master_volume": self._volume_slider.value(),
        }
        voice_id = self.voice.saved_choice()
        if voice_id:
            changes["voice_id"] = voice_id
        save_session(None, **changes)

    # -- voice ---------------------------------------------------------------

    def refresh_voices(self) -> None:
        """Read the voices again, for example after an installation."""
        self.voice.refresh()

    def _selected_voice_id(self) -> str:
        return self.voice.selected_id()

    def select_voice(self, voice_id: str) -> bool:
        """Select a voice, or queue it for the next start while the session is running."""
        if not self.voice.has(voice_id):
            self._on_status(
                tr(
                    "Этот голос недоступен. Текущий голос не изменён.",
                    "This voice is unavailable. The current voice has not changed.",
                ),
                "error",
            )
            return False
        if self._running:
            self._deferred_voice = voice_id
            self._on_status(
                tr(
                    "Новый голос выбран для следующего запуска.",
                    "The new voice will be used on the next start.",
                ),
                "info",
            )
        else:
            self.voice.select(voice_id)
        return True

    def _apply_recommendation(self, engine: str) -> None:
        voice_id = self.voice.recommended_id(engine)
        if not voice_id or not self.select_voice(voice_id):
            self._on_status(
                tr(
                    "Нет доступного голоса рекомендованного движка. Откройте каталог.",
                    "The recommended engine has no available voice. Open the catalog.",
                ),
                "info",
            )

    # -- audio ---------------------------------------------------------------

    def _selected_device(self) -> str | None:
        return self.audio.selected_device()

    def reflect_master_volume(self, value: int) -> None:
        """Mirror a change that the queue panel has already applied to the controller."""
        self.audio.reflect_volume(value)
        preview_controller().set_gain(value / 100)

    def _on_volume_changed(self, value: int) -> None:
        preview_controller().set_gain(value / 100)
        self._controller.set_volume(value / 100)
        self.master_volume_changed.emit(value)

    # -- state of the controls -----------------------------------------------

    def _is_youtube(self) -> bool:
        return self.platform == "youtube"

    def _target(self) -> str:
        edit = self._video_id_edit if self._is_youtube() else self._channel_edit
        return edit.text().strip()

    def _sync_controls(self) -> None:
        idle = not self._running
        youtube = self._is_youtube()
        ready = idle and not self.twitch.busy and not self.calibration.busy
        startable = ready and bool(self._target().strip("# ")) and not self.audio.unavailable
        self._start_button.setEnabled(startable or (self._running and not self._stopping))
        self._channel_edit.setEnabled(idle and not youtube)
        self._video_id_edit.setEnabled(idle and youtube)
        self._twitch_button.setEnabled(ready and not youtube)
        self.calibration.set_enabled(enabled=ready)
        for widget in (self._platform_combo, self._voice_list, self._device_combo):
            widget.setEnabled(idle)

    def _on_platform_changed(self) -> None:
        youtube = self._is_youtube()
        self._channel_edit.setVisible(not youtube)
        self._video_id_edit.setVisible(youtube)
        self.twitch.setVisible(not youtube)
        self._target_label.setText(
            tr("Ссылка или ID YouTube-эфира", "YouTube stream link or ID")
            if youtube
            else tr("Канал Twitch", "Twitch channel")
        )
        self._target_label.setBuddy(self._video_id_edit if youtube else self._channel_edit)
        self._sync_controls()

    # -- start and stop ------------------------------------------------------

    def _on_start_stop(self) -> None:
        if self._running:
            self._stop_without_blocking_ui()
        elif self._claim_output() and self._start():
            self._remember_start()

    def _claim_output(self) -> bool:
        """Take the output from a preview, which may need a moment to stop."""
        if preview_controller().set_streaming(active=True):
            return True
        preview_controller().set_streaming(active=False)
        self._on_status(
            tr(
                "Останавливаю прослушивание. Через мгновение нажмите Старт ещё раз.",
                "Stopping the preview. Press Start again in a moment.",
            ),
            "info",
        )
        return False

    def _start(self) -> bool:
        self._show_warning("")
        try:
            self._controller.start(
                self._target(),
                self._selected_voice_id(),
                device=self._selected_device(),
                platform=self.platform,
            )
        except Exception as exc:
            preview_controller().set_streaming(active=False)
            self._on_status(
                tr("Не удалось запустить: {0}", "Could not start: {0}").format(error_text(exc)),
                "error",
            )
            return False
        self._set_running(running=True)
        self._run_number += 1
        self._on_status(tr("Подключаемся к чату…", "Connecting to the chat…"), "info")
        return True

    def _remember_start(self) -> None:
        try:
            self.audio.save_device()
            self._save_session()
        except OSError:
            self._on_status(
                tr(
                    "Озвучка запущена; настройки не удалось сохранить.",
                    "Speech is running, but the settings could not be saved.",
                ),
                "info",
            )

    def _set_running(self, *, running: bool) -> None:
        self._running = self.voice.locked = self.twitch.locked = running
        self._stopping = False
        self._start_button.setText(tr("Стоп", "Stop") if running else tr("Старт", "Start"))
        self._sync_controls()

    def _stop_without_blocking_ui(self) -> None:
        self._stopping = True
        self._start_button.setText(tr("Остановка…", "Stopping…"))
        self._sync_controls()
        self._controller.stop(timeout=0)
        self._finish_after_stop(self._run_number)

    def _finish_after_stop(self, run_number: int) -> None:
        if not self._running or run_number != self._run_number:
            return
        if self._controller.running:
            QTimer.singleShot(_STOP_POLL_MS, lambda: self._finish_after_stop(run_number))
            return
        preview_controller().set_streaming(active=False)
        self._set_running(running=False)
        if self._deferred_voice:
            voice_id, self._deferred_voice = self._deferred_voice, ""
            self.select_voice(voice_id)
        if self._closing_after_stop:
            self._closing_after_stop = False
            QTimer.singleShot(0, self.close)

    def _show_warning(self, text: str) -> None:
        self.warning.setText(text)
        self.warning.setVisible(bool(text))

    def _on_status(self, text: str, kind: str) -> None:
        if kind == "warning":
            self._show_warning(text)
            return
        self._status_label.setText(text)
        set_style_state(self._status_label, "role", _STATUS_ROLES.get(kind, "normal"))
        if kind == "stopped" and self._running:
            self._finish_after_stop(self._run_number)

    @override
    def closeEvent(self, a0: QCloseEvent | None) -> None:
        self.twitch.cancel()
        if self._running:
            self._closing_after_stop = True
            self._stop_without_blocking_ui()
            if self._running:
                if a0 is not None:
                    a0.ignore()
                return
        try:
            self._save_session()
        except OSError:
            # An unwritable profile must not keep the window open.
            self._on_status(
                tr("Настройки не удалось сохранить.", "The settings could not be saved."), "error"
            )
        super().closeEvent(a0)
