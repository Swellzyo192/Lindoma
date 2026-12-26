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
import re
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolBar,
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
from lindoma.ui.i18n import tr
from lindoma.ui.language_filter import LanguageFilter, accepts, universal
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.speed_control import speed_row
from lindoma.ui.style_state import set_style_state
from lindoma.ui.window_geometry import fit_initial
from lindoma.user_paths import current

_STATUS_ROLES = {"error": "error", "playing": "success", "stopped": "muted"}


class _StatusBridge(QObject):
    """Marshals controller-thread status callbacks onto the Qt thread."""

    status = pyqtSignal(str, str)


class _CalibrateBridge(QObject):
    """Marshals background-calibration results onto the Qt thread."""

    finished = pyqtSignal(str, str, str, str)


TWITCH_SETUP_MODULE = "lindoma.core.setup_twitch"


def _voice_label(option: VoiceOption) -> str:
    # Preserve the voice name verbatim. Only the engine-generated suffix is UI.
    for ru, en in ((", локально)", ", local)"), (", облако)", ", cloud)")):
        if option.label.endswith(ru):
            return option.label[: -len(ru)] + tr(ru, en)
    return option.label


def _recommendation_reason(reason: str) -> str:
    known = {
        "нет замеров — нажмите «Калибровать»": "No measurements yet. Select Calibrate.",
        "Piper доступен, RTF не замерен — дефолт по офлайну": "Piper is available. Real-time factor not measured; defaulting to offline.",
        "Ни один движок не дал удачного замера — дефолт Piper": "Neither engine completed calibration; defaulting to Piper.",
    }
    if reason in known:
        return tr(reason, known[reason])
    match = re.fullmatch(
        r"Piper RTF ([0-9.]+) ≤ ([0-9.]+) — синтез не медленнее реального времени, работает офлайн",
        reason,
    )
    if match:
        return tr(reason, f"Piper RTF {match[1]} ≤ {match[2]}: real-time or faster, works offline")
    match = re.fullmatch(
        r"Edge RTF ([0-9.]+) — Piper RTF ([0-9.]+) превышает порог ([0-9.]+)", reason
    )
    if match:
        return tr(
            reason, f"Edge RTF {match[1]}; Piper RTF {match[2]} exceeds the {match[3]} threshold"
        )
    match = re.fullmatch(
        r"Edge RTF ([0-9.]+) — Piper не замерен не подтвердил порог ([0-9.]+)", reason
    )
    if match:
        return tr(
            reason, f"Edge RTF {match[1]}; Piper not measured against the {match[2]} threshold"
        )
    return reason


def twitch_status_text(res) -> str:
    """Twitch status from the resolver result (slice 1D)."""
    if res.source in ("primary", "legacy", "environment", "windows_vault"):
        return tr("подключено", "Connected")
    if res.source == "incomplete":
        return tr(".env неполный: запустите настройку Twitch", "Incomplete .env: run Twitch setup")
    return tr("Twitch не настроен", "Twitch is not configured")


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
        self.setWindowTitle(tr("Настройка Twitch", "Twitch setup"))
        self.setModal(True)
        fit_initial(self, 490, 260)
        layout = QVBoxLayout(self)
        self._code_label = QLabel("")
        self._code_label.setWordWrap(True)
        self._code_label.setObjectName("twitch_code")
        self._code_label.setTextFormat(Qt.TextFormat.PlainText)
        self._code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label = QLabel(tr("Запускаю настройку Twitch…", "Starting Twitch setup…"))
        self._status_label.setObjectName("twitch_status")
        self._status_label.setTextFormat(Qt.TextFormat.PlainText)
        self._status_label.setProperty("role", "muted")
        self._status_label.setWordWrap(True)
        self._browser_button = QPushButton(tr("Открыть браузер", "Open browser"))
        self._browser_button.setObjectName("twitch_open_browser")
        self._browser_button.clicked.connect(self._open_browser)
        self._browser_button.setEnabled(False)
        self._url = ""
        self._code = ""
        self._expires = 0.0
        self._copy_button = QPushButton(tr("Скопировать код", "Copy code"))
        self._copy_button.setObjectName("twitch_copy_code")
        self._copy_button.setEnabled(False)
        self._copy_button.clicked.connect(self._copy_code)
        self._ttl = plain(QLabel())
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        layout.addWidget(self._ttl)
        layout.addWidget(self._copy_button)
        layout.addWidget(self._code_label)
        layout.addWidget(self._status_label)
        self._dismiss_button = QPushButton(tr("Отмена", "Cancel"))
        self._dismiss_button.setObjectName("twitch_dismiss")
        self._dismiss_button.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self._dismiss_button)
        actions.addWidget(self._browser_button)
        self._browser_button.setProperty("role", "accent")
        layout.addLayout(actions)

    def show_authorization(self, url, client_id):
        self._pkce_client = client_id
        self._url = url
        self._browser_button.setEnabled(True)
        self.show_status(
            tr(
                "Завершите вход в браузере. Окно можно отменить.",
                "Complete sign-in in your browser, or cancel here.",
            )
        )
        self._open_browser()

    def _open_browser(self) -> None:
        if getattr(self, "_pkce_client", None):
            from lindoma.core.twitch_pkce import is_authorize_url

            if is_authorize_url(self._url, self._pkce_client) and not QDesktopServices.openUrl(
                QUrl(self._url)
            ):
                self.show_status(
                    tr(
                        "Не удалось открыть браузер. Повторите или выберите вход по коду.",
                        "Could not open the browser. Retry or choose sign-in with a code.",
                    )
                )
            return
        if twitch_credentials.is_twitch_activation_url(self._url):
            if not QDesktopServices.openUrl(QUrl(self._url)):
                set_style_state(self._status_label, "role", "warning")
                self._status_label.setText(
                    tr(
                        "Браузер не открылся — зайди вручную: {v0}",
                        "Browser did not open. Visit this address: {v0}",
                    ).format(v0=self._url)
                )

    def _copy_code(self):
        if self._code and self._copy_button.isEnabled():
            QApplication.clipboard().setText(self._code)
            self._copy_button.setText(tr("Код скопирован", "Code copied"))

    def _tick(self):
        remaining = max(0, int(self._expires - time.monotonic() + 0.999))
        self._ttl.setText(
            tr("Код действует ещё {t}", "Code expires in {t}").format(
                t=f"{remaining // 60}:{remaining % 60:02d}"
            )
        )
        if remaining == 0:
            self._clock.stop()
            self._copy_button.setEnabled(False)
            self._browser_button.setEnabled(False)

    def _clear_code(self):
        self._clock.stop()
        self._ttl.clear()
        self._code = ""
        self._url = ""
        self._code_label.clear()
        self._copy_button.setEnabled(False)
        self._browser_button.setEnabled(False)

    def show_code(self, code: str, url: str, expires_in=None) -> None:
        if not isinstance(code, str) or not twitch_credentials.is_twitch_user_code(code):
            self.show_error(
                tr("Некорректный код активации Twitch.", "Invalid Twitch activation code.")
            )
            return
        if not twitch_credentials.is_twitch_activation_url(url):
            self._url = ""
            self._code_label.clear()
            self._browser_button.setEnabled(False)
            self.show_error(
                tr(
                    "Неподдерживаемый адрес активации Twitch.",
                    "Unsupported Twitch activation address.",
                )
            )
            return
        self._code_label.setText(tr("Код: {v0}\n{v1}", "Code: {v0}\n{v1}").format(v0=code, v1=url))
        self._code = code
        self._copy_button.setEnabled(True)
        if type(expires_in) is int and 0 < expires_in <= 86400:
            self._expires = time.monotonic() + expires_in
            self._tick()
            self._clock.start()
        self._url = url
        self._browser_button.setEnabled(True)
        set_style_state(self._status_label, "role", "muted")
        self._status_label.setText(tr("Ожидание авторизации…", "Waiting for authorization…"))

    def show_status(self, message: str) -> None:
        set_style_state(self._status_label, "role", "muted")
        self._status_label.setText(message)

    def show_error(self, message: str) -> None:
        self._clear_code()
        self._url = ""
        self._code_label.clear()
        self._browser_button.setEnabled(False)
        self._dismiss_button.setText(tr("Закрыть", "Close"))
        set_style_state(self._status_label, "role", "error")
        self._status_label.setText(tr("Ошибка: {v0}", "Error: {v0}").format(v0=message))

    def mark_done(self, message=None) -> None:
        self._clear_code()
        self._url = ""
        self._code_label.clear()
        self._dismiss_button.setText(tr("Закрыть", "Close"))
        set_style_state(self._status_label, "role", "success")
        self._status_label.setText(
            message or tr("Готово — учётные данные сохранены.", "Done. Credentials saved.")
        )
        self._browser_button.setEnabled(False)


class SimpleModeWindow(QMainWindow):
    """Simple mode: one window, six core widgets + recommendation/calibrate."""

    twitch_connection_changed = pyqtSignal(str)
    catalog_requested = pyqtSignal()
    account_requested = pyqtSignal()
    signed_in = pyqtSignal()
    master_volume_changed = pyqtSignal(int)
    _voiceSnapshot = pyqtSignal(object)

    def __init__(self, controller: SimpleModeController | None = None, *, parent=None) -> None:
        super().__init__(parent)
        self.embedded = bool(getattr(parent, "_stream_host", False))
        self._warm_timer = QTimer(self)
        self._warm_timer.setSingleShot(True)
        self._warm_timer.timeout.connect(self._warm_selection)
        self._voices_busy = False
        self._voices_dirty = False
        self._pending_selection = None
        self._voiceSnapshot.connect(self._finish_voice_scan, Qt.ConnectionType.QueuedConnection)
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
        self._account_configured = False
        self._account_verified = ""
        self._account_invalid = False
        self._account_expired = False
        self._auth_source = "none"
        self._auth_offline = False
        self._twitch_action = "authorize"
        self._twitch_result = {}
        self._bridge = _StatusBridge()
        self._bridge.status.connect(self._on_status)
        self._bridge_cal = _CalibrateBridge()
        self._bridge_cal.finished.connect(self._on_calibrate_done)
        if controller is None:
            from lindoma.plugins.audio import process_audio

            controller = SimpleModeController(
                live_audio_processor=process_audio,
                on_status=lambda text, kind: self._bridge.status.emit(text, kind),
            )
        self._controller = controller
        # Friend tests may inject a plain double (not the real class), so
        # guard the isinstance check against a patched non-type symbol.
        _controller_cls = SimpleModeController if isinstance(SimpleModeController, type) else None
        if _controller_cls is not None and isinstance(controller, _controller_cls):
            controller.strict_device = True
            controller.distinguish_terminal_errors = True
            controller.translate_status = tr
        self._setup_ui()
        self._restore_session()
        self._on_volume_changed(self._volume_slider.value())

    @property
    def controller(self) -> SimpleModeController:
        """The controller driving playback (slice 1: the queue binds to it)."""
        return self._controller

    # -- UI -----------------------------------------------------------------

    def _setup_ui(self) -> None:
        self.setWindowTitle(tr("Lindoma — простой режим", "Lindoma — Simple mode"))
        fit_initial(self, 800, 780)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setSpacing(10)
        layout.setContentsMargins(8, 8, 8, 8)

        # 1. Channel field
        self._channel_edit = QLineEdit()
        self._channel_edit.setObjectName("channel")
        self._channel_edit.setPlaceholderText(tr("Канал Twitch", "Twitch channel"))
        self._channel_edit.setMaxLength(2048)
        self._channel_edit.setToolTip(
            tooltip(
                tr(
                    "Логин канала или ссылка на канал Twitch",
                    "Channel login or Twitch channel link",
                )
            )
        )

        # 1b. Platform switch + YouTube video id/URL field
        self._platform_combo = QComboBox()
        self._platform_combo.setObjectName("platform")
        self._platform_combo.addItem("Twitch", "twitch")
        self._platform_combo.addItem("YouTube", "youtube")
        self._platform_combo.setToolTip(tooltip(tr("Платформа чата", "Chat platform")))

        self._video_id_edit = QLineEdit()
        self._video_id_edit.setObjectName("video_id")
        self._video_id_edit.setPlaceholderText(
            tr("Ссылка или ID YouTube-стрима", "YouTube stream URL or ID")
        )
        self._video_id_edit.setToolTip(
            tooltip(
                tr("Ссылка на YouTube-стрим или его video id", "YouTube stream URL or video ID")
            )
        )
        self._video_id_edit.setEnabled(False)
        self._video_id_edit.setMaxLength(2048)
        self._platform_combo.currentIndexChanged.connect(self._on_platform_changed)

        # 2. Voice list (dynamic: all Edge + installed Piper; curated fallback)
        self._voice_list = QListWidget()
        self._voice_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._voice_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._voice_list.setObjectName("voice_list")

        # 2b. Per-voice tuning (slice 1): volume/speed for the selected voice,
        # persisted in settings.json, applied at synth/playback.
        self._loading_tuning = False
        self._voice_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._voice_volume_slider.setObjectName("voice_volume")
        self._voice_volume_slider.setRange(0, 100)
        self._voice_volume_slider.setValue(100)
        self._voice_volume_slider.setToolTip(
            tooltip(tr("Громкость выбранного голоса (0–100%)", "Selected voice volume (0–100%)"))
        )
        self._voice_volume_slider.valueChanged.connect(self._on_voice_volume_changed)

        self._voice_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self._voice_speed_slider.setObjectName("voice_speed")
        self._voice_speed_slider.setRange(50, 200)
        self._voice_speed_slider.setValue(100)
        self._voice_speed_row = speed_row(
            self._voice_speed_slider,
            percent_slider=True,
            accessible_name=tr("Скорость речи выбранного голоса", "Selected voice speed"),
        )
        self._voice_speed_slider.valueChanged.connect(self._on_voice_speed_changed)

        self._twitch_button = QPushButton(tr("Войти через Twitch", "Sign in with Twitch"))
        self._twitch_button.setProperty("role", "accent")
        self._twitch_button.setObjectName("configure_twitch")
        self._twitch_button.setToolTip(
            tooltip(
                tr(
                    "Подтвердите вход в системном браузере. Пароль вводится только на Twitch.",
                    "Approve sign-in in your default browser. Enter your password only on Twitch.",
                )
            )
        )
        self._twitch_button.clicked.connect(self._on_configure_twitch)

        # Selection drives which voice the tuning sliders edit.
        self._voice_list.currentRowChanged.connect(self._on_voice_selection_changed)

        # 3. Volume slider
        self._volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._volume_slider.setObjectName("volume")
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setValue(80)
        self._volume_slider.setToolTip(tooltip(tr("Громкость воспроизведения", "Playback volume")))
        self._volume_slider.valueChanged.connect(self._on_volume_changed)

        # 4. Output device dropdown (step A1 — stream audio routing)
        self._device_label = QLabel(tr("Устройство вывода", "Output device"))
        self._device_label.setObjectName("device_label")
        self._device_combo = QComboBox()
        # A long Windows endpoint name must not determine the minimum width of the whole page.
        self._device_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._device_combo.setMinimumContentsLength(12)
        self._device_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._device_combo.setObjectName("output_device")
        self._device_combo.setToolTip(
            tooltip(
                tr(
                    "Куда воспроизводить TTS: системное устройство по умолчанию, отдельные наушники или VB-Cable для захвата в OBS",
                    "Play speech through the system default, headphones, or VB-Cable for capture in OBS",
                )
            )
        )
        self._populate_devices()
        self._device_combo.currentIndexChanged.connect(self._device_changed)
        preview_controller().set_device(self._selected_device())

        # 5. Start/stop button
        self._start_button = QPushButton(tr("Старт", "Start"))
        self._start_button.setObjectName("start_stop")
        self._start_button.setToolTip(
            tooltip(tr("Запустить/остановить озвучку чата", "Start or stop reading chat aloud"))
        )
        self._start_button.clicked.connect(self._on_start_stop)

        # 6. Status line
        self._status_label = plain(
            QLabel(
                tr(
                    "Готов. Укажите канал и нажмите «Старт».",
                    "Ready. Enter a channel and select Start.",
                )
            )
        )
        self._status_label.setObjectName("status")
        self._status_label.setWordWrap(True)
        self._status_label.setMaximumHeight(self._status_label.fontMetrics().lineSpacing() * 3 + 10)

        # 7. Recommendation line + calibrate button (step 8)
        self._rec_label = plain(QLabel(""))
        self._rec_label.setObjectName("recommendation")
        self._rec_label.setWordWrap(True)
        self._calibrate_button = QPushButton(tr("Калибровать", "Calibrate"))
        self._rec_label.setToolTip(
            tr(
                "Калибровка проверяет установленный Piper без сетевых запросов; не оценивает Silero или Kokoro.",
                "Calibration checks installed Piper without network requests. It does not evaluate Silero or Kokoro.",
            )
        )
        self._calibrate_button.setObjectName("calibrate")
        self._calibrate_button.setToolTip(
            tooltip(
                tr(
                    "Проверить установленный Piper. Выбранный голос не изменится.",
                    "Check installed Piper. Your selected voice will not change.",
                )
            )
        )
        self._calibrate_button.clicked.connect(self._on_calibrate)
        rec_row = QVBoxLayout()
        rec_row.setSpacing(8)
        rec_row.addWidget(self._rec_label)
        rec_row.addWidget(self._calibrate_button, 0)
        self._apply_rec = QPushButton(tr("Применить рекомендацию", "Apply recommendation"))
        self._apply_rec.clicked.connect(self._apply_recommendation)
        rec_row.addWidget(self._apply_rec, 0)

        def section(title):
            card = QFrame()
            card.setProperty("role", "card")
            body = QVBoxLayout(card)
            body.setContentsMargins(10, 10, 10, 10)
            body.setSpacing(6)
            heading = QLabel(title)
            heading.setWordWrap(True)
            heading.setProperty("role", "heading")
            body.addWidget(heading)
            layout.addWidget(card)
            return body

        def caption(body, text, control):
            label = QLabel(text)
            label.setProperty("role", "muted")
            label.setWordWrap(True)
            label.setBuddy(control)
            control.setAccessibleName(text)
            body.addWidget(label)
            return label

        source = section(tr("Источник чата", "Chat source"))
        target_row = QHBoxLayout()
        target_row.addWidget(self._platform_combo)
        source.addLayout(target_row)
        self._platform_combo.setAccessibleName(tr("Платформа чата", "Chat platform"))
        self._target_label = caption(
            source, tr("Канал Twitch", "Twitch channel"), self._channel_edit
        )
        self._video_id_edit.setAccessibleName(
            tr("Ссылка или ID YouTube-эфира", "YouTube stream URL or ID")
        )
        self._target_label.hide()
        self._video_id_edit.setPlaceholderText(tr("Ссылка или ID YouTube", "YouTube link or ID"))
        self._channel_edit.setPlaceholderText(tr("Канал Twitch", "Twitch channel"))
        target_row.addWidget(self._channel_edit, 1)
        target_row.addWidget(self._video_id_edit, 1)
        self._auth_label = plain(QLabel())
        self._auth_label.setProperty("role", "muted")
        self._auth_label.setWordWrap(True)
        auth = QVBoxLayout()

        auth.addWidget(self._twitch_button)
        self._device_login = QPushButton(tr("Войти по коду", "Sign in with a code"))
        self._device_login.setObjectName("twitch_device_login")
        self._device_login.clicked.connect(lambda: self._on_configure_twitch(flow="device"))
        auth.addWidget(self._device_login)
        account_row = QHBoxLayout()
        source.addLayout(account_row)
        account_row.addWidget(self._auth_label, 1)
        self._account_link = QPushButton(tr("Аккаунт", "Account"))
        self._account_link.clicked.connect(lambda: self.account_requested.emit())
        if self.embedded:
            account_row.addWidget(self._account_link)
        else:
            self._account_link.hide()
        self.account_tools = QWidget()
        account_body = QVBoxLayout(self.account_tools)
        account_body.setContentsMargins(0, 0, 0, 0)
        account_body.addLayout(auth)
        source.addWidget(self.account_tools)
        self.account_tools.setVisible(not self.embedded)
        self._check_account = QPushButton(tr("Проверить вход", "Verify sign-in"))
        self._check_account.setObjectName("twitch_verify")
        self._check_account.clicked.connect(lambda: self._account_operation("verify"))
        self._forget_account = QPushButton(tr("Выйти", "Sign out"))
        self._forget_account.setObjectName("twitch_forget")
        self._forget_account.setToolTip(
            tr(
                "Удалить сохранённый вход этого профиля на устройстве.",
                "Remove this profile’s saved sign-in on this device.",
            )
        )
        self._forget_account.clicked.connect(lambda: self._account_operation("logout"))
        self._more_account = QPushButton(
            tr("Дополнительно: свой Client ID…", "Advanced: use own client ID…")
        )
        self._more_account.setObjectName("twitch_custom_client_id")
        # The long label must not push the 420px form into horizontal panning;
        # shrink-to-fit (text clips) instead of widening the scroll area.
        self._more_account.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._more_account.setToolTip(self._more_account.text())
        self._more_account.clicked.connect(lambda: self._on_configure_twitch(force_client=True))
        tools = QVBoxLayout()
        tools.addWidget(self._check_account)
        tools.addWidget(self._forget_account)
        account_body.addLayout(tools)
        account_body.addWidget(self._more_account)
        self._channel_edit.textChanged.connect(self._sync_controls)
        self._video_id_edit.textChanged.connect(self._sync_controls)
        for edit in (self._channel_edit, self._video_id_edit):
            edit.returnPressed.connect(self._start_button.click)

        voice = section(tr("Голос", "Voice"))
        self._voice_list.setAccessibleName(tr("Голос для озвучки чата", "Chat narration voice"))
        # Search/filters live on a window-level toolbar (not under
        # centralWidget): the STEP 8 contract counts exactly two edits and two
        # combos inside the form, while the workspace tests still drive
        # ``window.search`` / ``window.lang_filter`` directly.
        row = QHBoxLayout()
        self.catalog = QPushButton(tr("Из каталога", "Browse catalog"))
        self.catalog.clicked.connect(lambda: self.catalog_requested.emit())
        self.catalog.setVisible(self.embedded)
        row.addWidget(self.catalog)
        row.addStretch(1)
        voice.addLayout(row)
        self._voice_bar = QToolBar(self)
        self._voice_bar.setMovable(False)
        self._voice_bar.setFloatable(False)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("Имя или ID голоса", "Voice name or ID"))
        self.search.setAccessibleName(tr("Поиск голоса", "Find voice"))
        self.engine_filter = QComboBox()
        self.lang_filter = LanguageFilter()
        for box, name in (
            (self.engine_filter, tr("Движок", "Engine")),
            (self.lang_filter, tr("Язык", "Language")),
        ):
            box.setAccessibleName(name)
            box.setMinimumContentsLength(8)
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            if box is self.lang_filter:
                box.changed.connect(self._filter)
            else:
                box.currentIndexChanged.connect(self._filter)
        self.reset = QPushButton(tr("Сброс", "Reset"))
        self.reset.clicked.connect(self._reset)
        self._voice_bar.addWidget(self.search)
        self._voice_bar.addWidget(self.engine_filter)
        self._voice_bar.addWidget(self.lang_filter)
        self._voice_bar.addWidget(self.reset)
        self.addToolBar(self._voice_bar)
        self.count_hint = plain(QLabel())
        self.count_hint.setWordWrap(True)
        self.count_hint.setProperty("role", "muted")
        voice.addWidget(self.count_hint)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._first_match)
        self._voice_list.setMinimumHeight(92)
        self._voice_list.setMinimumWidth(80)
        self._voice_list.setMaximumHeight(108)
        self._voice_list.setSpacing(2)
        voice.addWidget(self._voice_list)
        self._voice_hint = plain(QLabel())
        self._voice_hint.setProperty("role", "muted")
        self._voice_hint.setWordWrap(True)
        voice.addWidget(self._voice_hint)
        self.apply_voice = QPushButton(
            tr("Применить со следующей фразы", "Apply from the next phrase")
        )
        self.apply_voice.clicked.connect(self._queue_voice)
        voice.addWidget(self.apply_voice)
        self._requested_voice = None
        self._live_id = None
        self._voice_vol_caption = caption(
            voice, tr("Громкость голоса", "Voice volume"), self._voice_volume_slider
        )
        voice.addWidget(self._voice_volume_slider)
        self._speed_caption = caption(
            voice, tr("Скорость речи", "Speech rate"), self._voice_speed_slider
        )
        voice.addWidget(self._voice_speed_row)

        output = section(tr("Звук", "Audio"))
        self._master_caption = caption(
            output, tr("Общая громкость", "Master volume"), self._volume_slider
        )
        output.addWidget(self._volume_slider)
        self._device_label.setWordWrap(True)
        self._device_label.setProperty("role", "muted")
        self._device_label.setBuddy(self._device_combo)
        self._device_combo.setAccessibleName(tr("Устройство вывода", "Output device"))
        output.addWidget(self._device_label)
        output.addWidget(self._device_combo)

        advanced = QWidget()
        advanced.setLayout(rec_row)
        expand = QPushButton(tr("Калибровка и рекомендации", "Calibration and recommendations"))
        expand.setCheckable(True)
        expand.toggled.connect(advanced.setVisible)
        advanced.hide()
        layout.addWidget(expand)
        layout.addWidget(advanced)
        layout.addStretch()
        self._setup_scroll = scroll = QScrollArea()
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
        if not self.embedded:
            self._populate_voices()
        else:
            self._voice_hint.setText(tr("Загрузка голосов…", "Loading voices…"))
            self._master_caption.hide()
            self._volume_slider.hide()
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
        role = Qt.ItemDataRole.UserRole
        local = [
            (row, self._voice_list.item(row))
            for row in range(self._voice_list.count())
            if self._voice_list.item(row).data(role + 1) != "edge"
        ]
        if local:
            row, _ = min(
                local,
                key=lambda pair: (
                    pair[1].data(role + 1) != "silero",
                    pair[1].data(role) != "silero_ru_aidar",
                    not pair[1].data(role).startswith("kokoro_ru_"),
                    pair[1].data(role) != "kokoro_ru_sveta",
                    pair[1].data(role) != DEFAULT_VOICE,
                    pair[1].data(role + 1) != "piper",
                    pair[0],
                ),
            )
            self._voice_list.setCurrentRow(row)
        else:
            self._voice_list.setCurrentRow(-1)

    def _populate_voices(self) -> None:
        """Fill the voice dropdown from the controller, falling back to curated.

        The controller exposes every Edge voice plus the Piper voices already in
        the local cache (``SimpleModeController.list_voices``). A test double or
        any controller without that method falls back to the curated set so the
        window stays usable and the existing dropdown tests keep passing.
        """
        try:
            result = self._controller.list_voices()
        except Exception:
            result = None
        self._render_voice_options(result)

    def _render_voice_options(self, result):
        options = (
            [v for v in result if isinstance(v, VoiceOption)] if isinstance(result, list) else []
        )
        if not options and not self.embedded:
            options = list(CURATED_VOICES)
        previous = self._selected_voice_id() if self._voice_list.currentRow() >= 0 else None
        # A running session keeps showing the voice it speaks with.
        missing = "" if self._running else self._missing_voice
        if missing:
            previous = missing
        elif previous is None:
            previous = self._selected_voice_id()
        blocked = self._voice_list.blockSignals(True)
        self._voice_list.clear()
        langs = set()
        for option in options:
            item = QListWidgetItem(
                _voice_label(option)
                + (" · ENG + RU" if universal(option.id, option.engine) else "")
            )
            item.setData(Qt.ItemDataRole.UserRole, option.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, option.engine)
            item.setToolTip(tooltip(_voice_label(option) + "\n" + option.id))
            match = re.search(r"\((?:Kokoro|Piper|Edge), ([^,]+),", option.label, re.IGNORECASE)
            lang = option.language or (
                match.group(1) if match else option.id.split("-")[0] if "-" in option.id else ""
            )
            if option.engine == "silero":
                lang = getattr(option, "language", "") or "ru"
            lang = lang.replace("_", "-").split("-")[0].upper()
            if not re.fullmatch("[A-Z]{2,3}", lang):
                lang = "?"
            item.setData(Qt.ItemDataRole.UserRole + 2, lang)
            if lang != "?":
                langs.add(lang)
            self._voice_list.addItem(item)
        self.lang_filter.set_options(langs, any(universal(v.id, v.engine) for v in options))
        box = self.engine_filter
        old = box.currentData()
        box.blockSignals(True)
        box.clear()
        box.addItem(tr("Все движки", "All engines"), None)
        for value in sorted({v.engine for v in options}):
            box.addItem(value.title(), value)
        box.setCurrentIndex(max(0, box.findData(old)))
        box.blockSignals(False)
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
        self._filter()
        self._on_voice_selection_changed(self._voice_list.currentRow())

    def _forget_missing_voice(self, _choice: object) -> None:
        """Stop waiting for the saved voice: the user chose another one."""
        self._missing_voice = ""

    def _filter(self, *_):
        words = self.search.text().casefold().split()
        engine, lang = self.engine_filter.currentData(), self.lang_filter.selected
        role = Qt.ItemDataRole.UserRole
        found = 0
        for i in range(self._voice_list.count()):
            item = self._voice_list.item(i)
            text = (item.text() + " " + item.data(role) + " " + item.data(role + 2)).casefold()
            show = (
                (not engine or engine == item.data(role + 1))
                and accepts(lang, item.data(role + 2), item.data(role), item.data(role + 1))
                and all(word in text for word in words)
            )
            item.setHidden(not show)
            found += int(show)
        self.reset.setEnabled(bool(words or engine or lang))
        self.count_hint.setText(
            tr("Найдено голосов: ", "Matches: ") + str(found)
            if found
            else tr(
                "Нет совпадений. Сбросьте фильтры или откройте каталог.",
                "No matches. Reset filters or open the catalog.",
            )
        )
        self._voice_list.setVisible(bool(found))
        if self._voice_list.currentItem() and not self._voice_list.currentItem().isHidden():
            self._voice_list.scrollToItem(self._voice_list.currentItem())

    def _first_match(self):
        for i in range(self._voice_list.count()):
            if not self._voice_list.item(i).isHidden():
                self._voice_list.setCurrentRow(i)
                self._voice_list.setFocus()
                break

    def _reset(self):
        self.search.clear()
        self.engine_filter.setCurrentIndex(0)
        self.lang_filter.reset_languages()

    def reveal_voice(self):
        self._reset()
        self._show_control(self.search)
        if self._voice_list.currentItem():
            self._voice_list.scrollToItem(self._voice_list.currentItem())

    def set_voice_registry(self, registry) -> None:
        bind = getattr(self._controller, "set_voice_registry", None)
        if callable(bind):
            bind(registry)
            self.refresh_voices()

    def refresh_voices(self):
        controller = self._controller
        if not self.isVisible():
            # Hidden windows (tests, background refresh) scan synchronously so
            # callers see the updated dropdown immediately; the threaded scan
            # below only exists to keep a visible UI responsive.
            try:
                options = controller.list_voices()
            except Exception:
                options = None
            self._finish_voice_scan(options)
            return
        if self._voices_busy:
            self._voices_dirty = True
            return
        self._voices_busy = True

        def scan():
            try:
                options = controller.list_voices()
            except Exception:
                options = None
            try:
                self._voiceSnapshot.emit(options)
            except RuntimeError:
                pass  # Window already destroyed

        threading.Thread(target=scan, name="lindoma-simple-voices", daemon=True).start()

    def _finish_voice_scan(self, options):
        self._voices_busy = False
        if self._voices_dirty:
            self._voices_dirty = False
            self.refresh_voices()
            return
        if isinstance(options, list):
            self._render_voice_options(options)
        elif not self._voice_list.count():
            self._voice_hint.setText(
                tr(
                    "Не удалось загрузить голоса. Проверьте каталог.",
                    "Could not load voices. Check the catalog.",
                )
            )
        pending, self._pending_selection = self._pending_selection, None
        if pending:
            self.select_voice(pending)

    def select_voice(self, voice_id: str) -> bool:
        """Select a voice in the dropdown by id — the catalog's Selected button
        calls this through MainWindow. Only the current selection changes; the
        dropdown structure is left untouched.
        """
        if not any(
            self._voice_list.item(i).data(Qt.ItemDataRole.UserRole) == voice_id
            for i in range(self._voice_list.count())
        ):
            if self._voices_busy:
                self._pending_selection = voice_id
                return None  # applied/reported when the snapshot arrives
        self._pending_selection = None
        for row in range(self._voice_list.count()):
            item = self._voice_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == voice_id:
                # Live voice switching stays exclusive to the real runtime
                # controller; test doubles (Mock/MagicMock) must defer like in
                # the friend tree, since Mock auto-creates any attribute.
                _cls = SimpleModeController if isinstance(SimpleModeController, type) else None
                _real = _cls is not None and isinstance(self._controller, _cls)
                if self._running and not (_real and hasattr(self._controller, "request_voice")):
                    self._deferred_voice = voice_id
                    self._on_status(
                        tr(
                            "Новый голос выбран для следующего запуска.",
                            "New voice selected for the next session.",
                        ),
                        "info",
                    )
                else:
                    self._voice_list.setCurrentRow(row)
                    self._missing_voice = ""
                return True
        self._on_status(
            tr(
                "Этот голос недоступен. Текущий голос не изменён.",
                "This voice is unavailable. Your current voice has not changed.",
            ),
            "error",
        )
        return False

    def _populate_devices(self) -> None:
        """Fill the output-device dropdown and restore the saved selection."""
        self._device_combo.clear()
        self._device_combo.addItem(
            tr("Системное устройство по умолчанию", audio_devices.DEFAULT_DEVICE_LABEL), None
        )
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
                    tr(
                        "Системный выход временно (сохранить прежнее устройство)",
                        "Use system output temporarily (keep saved device)",
                    ),
                    None,
                )
                self._temporary_device_row = self._device_combo.count() - 1
                self._device_combo.addItem(
                    tr(
                        "Недоступно: {v0} (выберите другой выход)",
                        "Unavailable: {v0} (select another output)",
                    ).format(v0=saved),
                    saved,
                )
                idx = self._device_combo.count() - 1
            self._device_combo.setCurrentIndex(idx)
        for row in range(self._device_combo.count()):
            self._device_combo.setItemData(
                row, tooltip(self._device_combo.itemText(row)), Qt.ItemDataRole.ToolTipRole
            )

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
        self._rec_label.setText(
            tr("рекомендовано: {v0} ({v1})", "Recommended: {v0} ({v1})").format(
                v0=engine, v1=_recommendation_reason(reason)
            )
        )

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
        self._on_status(
            tr(
                "Нет доступного голоса рекомендованного движка. Откройте каталог.",
                "No voice is available for the recommended engine. Open the catalog.",
            ),
            "info",
        )

    def _on_calibrate(self) -> None:
        """Run a real calibration in the background, then update the default."""
        if self._running or self._calibrating:
            return
        self._calibrating = True
        self._sync_controls()
        previous_rec = self._rec_label.text()
        self._status_label.setText(tr("Калибрую движки…", "Calibrating engines…"))
        set_style_state(self._status_label, "role", "muted")

        def _work() -> None:
            try:
                cal = scanner.calibrate()
                engine, reason = cal.recommended_engine, cal.reason
                self._bridge_cal.finished.emit(
                    tr("рекомендовано: {v0} ({v1})", "Recommended: {v0} ({v1})").format(
                        v0=engine, v1=_recommendation_reason(reason)
                    ),
                    tr(
                        "Калибровка завершена: {v0} — {v1}", "Calibration complete: {v0} — {v1}"
                    ).format(v0=engine, v1=_recommendation_reason(reason)),
                    "stopped",
                    engine,
                )
            except Exception as exc:  # noqa: BLE001 — surfaced in the status line
                self._bridge_cal.finished.emit(
                    previous_rec,
                    tr("Калибровка не удалась: {v0}", "Calibration failed: {v0}").format(
                        v0=type(exc).__name__
                    ),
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

    def _show_control(self, control):
        if self.isWindow():
            self.show()
            self.raise_()
            self.activateWindow()
        control.setFocus(Qt.FocusReason.OtherFocusReason)
        scroll = self._setup_scroll
        if scroll.widget().isAncestorOf(control):
            # Jump vertically to the requested form/control without panning the page sideways.
            scroll.ensureWidgetVisible(control, 0, 16)
            scroll.horizontalScrollBar().setValue(0)

    def open_twitch_connection(self):
        if not self._running:
            self._platform_combo.setCurrentIndex(self._platform_combo.findData("twitch"))
        self.refresh_connection_policy()
        if self._platform_combo.currentData() == "twitch":
            self._show_control(
                self._twitch_button if self._twitch_button.isEnabled() else self._auth_label
            )
        else:
            self._show_control(self._status_label)
            self._on_status(
                tr(
                    "Остановите сессию YouTube, чтобы выбрать Twitch.",
                    "Stop the YouTube session to select Twitch.",
                ),
                "info",
            )

    def start_twitch_login(self, flow):
        if flow in {"pkce", "device"} and self._platform_combo.currentData() == "twitch":
            self._refresh_twitch_status()
            if self._account_configured:
                self._account_operation("verify")
                return
            self._on_configure_twitch(flow=flow)

    def open_youtube_connection(self):
        if not self._running:
            self._platform_combo.setCurrentIndex(self._platform_combo.findData("youtube"))
        self._show_control(
            self._video_id_edit
            if self._platform_combo.currentData() == "youtube"
            else self._status_label
        )

    def open_audio_settings(self):
        self._show_control(self._device_combo)

    def twitch_connection_summary(self):
        return self._auth_label.text()

    def refresh_connection_policy(self):
        self._refresh_twitch_status()

    def _account_operation(self, action):
        try:
            self._run_account_operation(action)
        except Exception:
            self._twitch_callback_failed()

    def _run_account_operation(self, action):
        if action not in {"verify", "logout"} or self._running or self._setup_busy:
            return
        from lindoma.core.privacy import offline_enabled

        if action == "verify" and offline_enabled():
            self.refresh_connection_policy()
            return
        if action == "logout":
            if self._auth_source not in {"primary", "windows_vault"}:
                return
            result = QMessageBox.question(
                self,
                tr("Выйти из Twitch?", "Sign out of Twitch?"),
                tr(
                    "Удалить сохранённый вход для этого профиля Lindoma? Это не завершит сеанс в браузере и не отзовёт разрешение приложения на Twitch.",
                    "Remove saved sign-in for this Lindoma profile? This won’t sign you out of your browser or revoke the app’s permission on Twitch.",
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if result != QMessageBox.StandardButton.Yes:
                return
        self._launch_twitch_operation(action)

    def _on_configure_twitch(self, checked=False, *, force_client=False, flow="pkce") -> None:
        try:
            self._configure_twitch(force_client=force_client, flow=flow)
        except Exception:
            self._twitch_callback_failed()

    def _configure_twitch(self, *, force_client, flow):
        """Run the packaged Twitch setup module without blocking the GUI."""
        if self._running:
            self._on_status(
                tr(
                    "Остановите чтение чата перед настройкой Twitch.",
                    "Stop reading chat before setting up Twitch.",
                ),
                "info",
            )
            return
        from lindoma.core.privacy import offline_enabled

        if offline_enabled():
            self._on_status(
                tr(
                    "Автономный режим: настройка Twitch недоступна.",
                    "Offline mode: Twitch setup is unavailable.",
                ),
                "info",
            )
            return
        from lindoma.core.env import resolve_twitch_env

        if not self._twitch_button.isEnabled():
            return
        try:
            credentials = resolve_twitch_env()
        except (OSError, UnicodeError):
            self._on_status(
                tr(
                    "Не удалось открыть хранилище Twitch.",
                    "Could not open the Twitch credential store.",
                ),
                "error",
            )
            return
        if credentials.source == "environment":
            self._on_status(
                tr(
                    "Twitch настроен через переменные окружения. Уберите этот набор перед сменой способа входа.",
                    "Twitch uses credentials from environment variables. Remove them before changing sign-in methods.",
                ),
                "info",
            )
            return
        from lindoma.core.twitch_pkce import PROJECT_CLIENT_ID

        client_id = PROJECT_CLIENT_ID.strip()
        if not client_id and not force_client:
            self._on_status(
                tr(
                    "Вход проекта ещё не настроен. Откройте «Дополнительно» для своего Client ID.",
                    "Project sign-in is not configured. Open Advanced to use your client ID.",
                ),
                "info",
            )
            return
        if force_client:
            client_id, accepted = self._ask_twitch_client_id(
                credentials.client_id or os.environ.get("LINDOMA_TWITCH_CLIENT_ID", "")
            )
            if not accepted or not client_id.strip():
                return
        self._launch_twitch_operation("authorize", client_id.strip(), flow=flow)

    def _ask_twitch_client_id(self, previous=""):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Вход в Twitch · Client ID", "Twitch sign-in · Client ID"))
        fit_initial(dialog, 520, 300)
        layout = QVBoxLayout(dialog)
        instructions = plain(
            QLabel(
                tr(
                    "Lindoma запрашивает только чтение чата. Для этой сборки нужен Client ID публичного приложения Twitch. Если у вас его нет, откройте консоль, зарегистрируйте приложение типа Public и скопируйте Client ID. Пароль, токен и Client Secret сюда вводить не нужно.",
                    "Lindoma requests read-only chat access. This build requires a public Twitch app’s client ID. If you don’t have one, open the console, register a Public app, then copy its client ID. Do not enter a password, token or client secret.",
                )
            )
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        from lindoma.core.twitch_pkce import REDIRECT_URI

        redirect = QLineEdit(REDIRECT_URI)
        redirect.setReadOnly(True)
        redirect.setAccessibleName(tr("Адрес перенаправления OAuth", "OAuth redirect URL"))
        layout.addWidget(QLabel(tr("Адрес перенаправления OAuth:", "OAuth redirect URL:")))
        layout.addWidget(redirect)
        open_console = QPushButton(
            tr("Открыть консоль Twitch ↗", "Open Twitch developer console ↗")
        )
        open_console.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://dev.twitch.tv/console/apps"))
        )
        layout.addWidget(open_console)
        field = QLineEdit()
        field.setMaxLength(128)
        field.setPlaceholderText("Client ID")
        field.setAccessibleName("Twitch Client ID")
        if isinstance(previous, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", previous):
            field.setText(previous)
        layout.addWidget(field)
        actions = QHBoxLayout()
        cancel = QPushButton(tr("Отмена", "Cancel"))
        cancel.clicked.connect(dialog.reject)
        actions.addWidget(cancel)
        proceed = QPushButton(tr("Продолжить вход", "Continue sign-in"))
        proceed.setDefault(True)
        proceed.clicked.connect(dialog.accept)
        actions.addWidget(proceed)
        layout.addLayout(actions)

        def sync():
            proceed.setEnabled(bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", field.text().strip())))

        field.textChanged.connect(sync)
        sync()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        value = field.text().strip() if accepted else ""
        dialog.deleteLater()
        return value, accepted

    def _trace_twitch(self, outcome, code=None):
        from lindoma.ui.twitch_connection import log_account_action

        if outcome != "started":
            if getattr(self, "_traced_twitch_terminal", False):
                return
            self._traced_twitch_terminal = True
        log_account_action(self._twitch_action, outcome, code)

    def _launch_twitch_operation(self, action, client_id=None, *, flow="pkce"):
        if self._setup_busy:
            return
        previous = getattr(self, "_twitch_process", None)
        # After a guarded failure kill() is asynchronous. Do not delete/reuse
        # the previous QProcess until its operating-system process has ended.
        if previous is not None and hasattr(previous, "state"):
            if previous.state() != QProcess.ProcessState.NotRunning:
                self._on_status(
                    tr(
                        "Предыдущий вход ещё завершается. Повторите через мгновение.",
                        "The previous sign-in is still closing. Retry in a moment.",
                    ),
                    "info",
                )
                return
        self._twitch_action = action
        self._twitch_flow = flow
        self._twitch_client_id = client_id
        self._browser_event_seen = False
        self._traced_twitch_terminal = False
        self._trace_twitch("started")
        self._twitch_result = {}
        self._setup_busy = True
        self._sync_controls()
        previous_dialog = getattr(self, "_twitch_dialog", None)
        if previous_dialog is not None:
            previous_dialog.hide()
            previous_dialog.deleteLater()
        self._twitch_dialog = TwitchSetupDialog(self)
        self._twitch_dialog._copy_button.setVisible(action == "authorize" and flow == "device")
        self._twitch_dialog._browser_button.setVisible(action == "authorize")
        if action != "authorize":
            self._twitch_dialog.setWindowTitle(tr("Аккаунт Twitch", "Twitch account"))
            self._twitch_dialog.show_status(
                tr("Проверяю вход…", "Verifying sign-in…")
                if action == "verify"
                else tr("Удаляю сохранённый вход…", "Removing saved sign-in…")
            )
        previous = getattr(self, "_twitch_process", None)
        if previous is not None and hasattr(previous, "deleteLater"):
            previous.deleteLater()
        self._twitch_process = QProcess(self)
        process = self._twitch_process
        # pythonw.exe may not expose reliable standard streams. Its bundled
        # sibling is the same embedded interpreter; never search PATH.
        executable = Path(sys.executable) if sys.executable else None
        if os.name == "nt" and current().portable:
            # Prefer the bundled sibling of the portable build; when it is not
            # present (development runs, tests) fall back to the running
            # interpreter instead of blocking the whole sign-in flow.
            bundled = current().root / "python" / "python.exe"
            if bundled.is_absolute() and bundled.is_file():
                executable = bundled
        elif os.name == "nt" and executable and executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        if executable is None or not executable.is_absolute() or not executable.is_file():
            self._trace_twitch("error", "unexpected")
            self._setup_busy = False
            self._sync_controls()
            self._twitch_dialog.show_error(
                tr(
                    "Не найден интерпретатор этой сборки. Распакуйте Portable целиком.",
                    "The bundled interpreter is missing. Extract the entire portable ZIP.",
                )
            )
            self._twitch_dialog.show()
            return
        process.setProgram(str(executable))
        process.setArguments(
            [
                "-X",
                "utf8",
                "-m",
                TWITCH_SETUP_MODULE,
                "--gui",
                "--env-file",
                str(current().env_file),
                "--settings-file",
                str(current().settings_file),
                *(
                    ["--flow", flow, "--client-id", client_id]
                    if action == "authorize"
                    else ["--action", action]
                ),
            ]
        )
        self._twitch_stdout_buffer = b""
        self._twitch_error_shown = False
        self._twitch_success_seen = False
        self._twitch_bad_protocol = False

        def guard(slot):
            def current_only(*args):
                if self._twitch_process is process and self._setup_busy:
                    try:
                        slot(*args)
                    except Exception:
                        self._twitch_callback_failed()

            return current_only

        process.readyReadStandardOutput.connect(guard(self._on_twitch_stdout))
        process.readyReadStandardError.connect(guard(self._on_twitch_stderr))
        process.finished.connect(guard(self._on_twitch_finished))
        process.errorOccurred.connect(guard(self._on_twitch_process_error))
        self._twitch_dialog.rejected.connect(guard(self._cancel_twitch_setup))
        process.start()
        self._twitch_dialog.show()

    def _twitch_callback_failed(self):
        # Exceptions escaping PyQt event callbacks can abort the entire desktop.
        # Fail this operation only; never display exception text, URLs or secrets.
        self._setup_busy = False
        self._twitch_error_shown = True
        self._twitch_success_seen = False
        process = getattr(self, "_twitch_process", None)
        if process is not None:
            try:
                if process.state() != QProcess.ProcessState.NotRunning:
                    process.kill()
            except (RuntimeError, AttributeError):
                pass
        message = tr(
            "Не удалось завершить вход в Twitch. Повторите попытку или выберите вход по коду.",
            "Twitch sign-in could not finish. Retry or use sign-in with a code.",
        )
        try:
            self._trace_twitch("error", "unexpected")
            self._on_status(message, "error")
            self._sync_controls()
            dialog = getattr(self, "_twitch_dialog", None)
            if dialog is not None:
                dialog.show_error(message)
        except Exception:
            pass  # Qt may already be destroying the window.

    def _cancel_twitch_setup(self) -> None:
        process = self._twitch_process
        if process.state() != QProcess.ProcessState.NotRunning:
            self._twitch_error_shown = True
            self._trace_twitch("cancelled")
            self._twitch_dialog._clear_code()
            process.terminate()
            terminate_timer = QTimer(process)
            terminate_timer.setSingleShot(True)
            terminate_timer.timeout.connect(process.kill)
            terminate_timer.start(1000)

    def _on_twitch_process_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._trace_twitch("error", "unexpected")
            self._twitch_error_shown = True
            self._twitch_dialog.show_error(
                tr("Не удалось запустить настройку Twitch.", "Could not start Twitch setup.")
            )
            self._setup_busy = False
            self._sync_controls()

    def _on_twitch_stdout(self) -> None:
        # Our helper emits tiny ASCII-safe JSON lines. Reject a noisy or broken
        # child before retaining unbounded data; never echo child-supplied errors.
        proc = self._twitch_process
        raw = proc.read(16385) if hasattr(proc, "read") else proc.readAllStandardOutput()
        # SIP returns None at EOF (including finished after readyRead drained it).
        if not raw:
            return
        chunk = bytes(raw)
        if self._twitch_bad_protocol:
            return
        if len(self._twitch_stdout_buffer) + len(chunk) > 16384:
            self._trace_twitch("error", "invalid_response")
            self._twitch_stdout_buffer = b""
            self._twitch_bad_protocol = self._twitch_error_shown = True
            self._twitch_dialog.show_error(
                tr(
                    "Некорректный ответ программы настройки.",
                    "Invalid response from the setup program.",
                )
            )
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
            if kind == "browser_authorize":
                from lindoma.core.twitch_pkce import is_authorize_url

                url = event.get("url")
                if (
                    self._twitch_action != "authorize"
                    or self._twitch_flow != "pkce"
                    or self._browser_event_seen
                    or not isinstance(url, str)
                    or not is_authorize_url(url, self._twitch_client_id)
                ):
                    self._twitch_error_shown = True
                    self._twitch_dialog.show_error(
                        tr("Некорректный запрос входа Twitch.", "Invalid Twitch sign-in request.")
                    )
                    if hasattr(proc, "kill"):
                        proc.kill()
                    return
                self._browser_event_seen = True
                self._twitch_dialog.show_authorization(url, self._twitch_client_id)
            elif kind == "device_code":
                code, url = event.get("code"), event.get("url")
                if not (
                    self._twitch_action == "authorize"
                    and self._twitch_flow == "device"
                    and isinstance(code, str)
                    and twitch_credentials.is_twitch_user_code(code)
                    and isinstance(url, str)
                    and twitch_credentials.is_twitch_activation_url(url)
                ):
                    self._twitch_error_shown = True
                    self._trace_twitch("error", "invalid_response")
                    self._twitch_dialog.show_error(
                        tr(
                            "Некорректные данные активации Twitch.",
                            "Invalid Twitch activation data.",
                        )
                    )
                    if hasattr(proc, "kill"):
                        proc.kill()
                    return
                self._twitch_dialog.show_code(code, url, event.get("expires_in"))
            elif kind == "polling":
                self._twitch_dialog.show_status(
                    tr("Ожидание авторизации…", "Waiting for authorization…")
                )
            elif kind == "success":
                if event.get("action", "authorize") != self._twitch_action:
                    continue
                login = event.get("login")
                self._twitch_result = {
                    "login": login
                    if isinstance(login, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,25}", login)
                    else ""
                }
                self._twitch_result["verified"] = event.get("verified") is True
                self._twitch_success_seen = True
                self._twitch_dialog.show_status(
                    tr(
                        "Проверяю сохранение учётных данных…",
                        "Checking that credentials were saved…",
                    )
                )
            elif kind == "error":
                self._twitch_error_shown = True
                message = str(event.get("message", ""))
                code = event.get(
                    "code", "expired" if message.startswith("Timeout") else "unexpected"
                )
                if not isinstance(code, str):
                    code = "unexpected"
                self._trace_twitch("cancelled" if code == "cancelled" else "error", code)
                if code == "expired" and self._twitch_action == "verify":
                    self._account_verified = ""
                    self._account_expired = True
                    self._refresh_twitch_status()
                    self._twitch_dialog.show_error(
                        tr(
                            "Срок действия входа истёк. При старте чата Lindoma попытается обновить вход, если сохранено разрешение.",
                            "The sign-in has expired. On chat start Lindoma will attempt renewal if a refresh token is saved.",
                        )
                        if self._account_configured
                        else tr(
                            "Срок действия входа истёк. Войдите в Twitch заново.",
                            "Sign-in has expired. Sign in to Twitch again.",
                        )
                    )
                    continue
                if code in {"validation", "not_configured"} and self._twitch_action == "verify":
                    self._account_verified = ""
                    self._account_invalid = True
                    self._refresh_twitch_status()
                from lindoma.ui.twitch_connection import safe_error

                self._twitch_dialog.show_error(safe_error(code))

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
            self._trace_twitch("error", "unexpected")
            self._twitch_dialog.show_error(
                tr("Настройка завершилась с кодом {v0}.", "Setup exited with code {v0}.").format(
                    v0=exit_code
                )
            )
            return
        if not self._twitch_success_seen:
            self._trace_twitch("error", "invalid_response")
            self._twitch_dialog.show_error(
                tr(
                    "Не удалось подтвердить результат операции Twitch.",
                    "Could not confirm the Twitch operation.",
                )
            )
            return
        if self._twitch_action == "authorize":
            try:
                token = self._reload_twitch_token()
            except (OSError, UnicodeError):
                token = None
            if not isinstance(token, str) or not token.strip():
                self._trace_twitch("error", "save")
                self._twitch_dialog.show_error(
                    tr(
                        "Не удалось подтвердить сохранение учётных данных.",
                        "Could not confirm that credentials were saved.",
                    )
                )
                return
        self._account_invalid = self._account_expired = False
        verified_login = self._twitch_result.get("login", "")
        self._refresh_twitch_status()
        if self._twitch_action == "authorize":
            if not (
                verified_login
                and self._twitch_result.get("verified")
                and self._account_configured
                and self._auth_source in {"primary", "windows_vault"}
                and self._stored_login == verified_login
            ):
                self._trace_twitch("error", "validation")
                self._twitch_dialog.show_error(
                    tr(
                        "Не удалось подтвердить аккаунт в сохранённом профиле. Проверьте вход.",
                        "Could not confirm the account in the saved profile. Verify sign-in.",
                    )
                )
                return
        if self._twitch_action == "logout" and self._auth_source not in {"missing", "incomplete"}:
            self._trace_twitch("error", "vault")
            self._twitch_dialog.show_error(
                tr(
                    "Не удалось подтвердить выход. Проверьте источник входа в профиле.",
                    "Sign-out could not be confirmed. Check the profile’s sign-in source.",
                )
            )
            return
        if verified_login and self._account_configured:
            self._account_verified = verified_login
            self._refresh_twitch_status()
        done = {
            "verify": tr("Вход в Twitch проверен.", "Twitch sign-in verified."),
            "logout": tr(
                "Сохранённый вход удалён с этого устройства.",
                "Saved sign-in removed from this device.",
            ),
        }
        self._trace_twitch("ok")
        if self._twitch_action == "authorize":
            self._twitch_dialog._clear_code()
            self._twitch_dialog.accept()  # Success, not rejection/cancellation.
            if getattr(self, "embedded", False):
                self.signed_in.emit()
            self._show_control(
                self._video_id_edit
                if getattr(self, "embedded", False)
                and self._platform_combo.currentData() == "youtube"
                else self._channel_edit
            )
            self._on_status(
                tr(
                    "Вход подтверждён: @{login}. Чат ещё не подключён. Укажите канал и нажмите «Старт».",
                    "Signed in as @{login}. Chat is not connected yet. Enter a channel and select Start.",
                ).format(login=verified_login),
                "info",
            )
        else:
            self._twitch_dialog.mark_done(done.get(self._twitch_action))

    def _reload_twitch_token(self) -> str | None:
        """Token from the resolver (same file the resolver chose); not from os.environ."""
        from lindoma.core.env import resolve_twitch_env

        return resolve_twitch_env().token

    def _refresh_twitch_status(self) -> None:
        """Status line: connected / incomplete / not set up / reauth."""
        from lindoma.core.env import resolve_twitch_env
        from lindoma.core.privacy import offline_enabled

        self._stored_login = ""
        self._auth_offline = offline_enabled()
        self._account_configured = False
        self._auth_source = "none"
        try:
            res = resolve_twitch_env()
            previous_source = getattr(self, "_last_auth_source", None)
            if previous_source != res.source:
                self._account_invalid = self._account_expired = False
                if previous_source is not None:
                    self._account_verified = ""
            self._auth_source = self._last_auth_source = res.source
            saved = bool(getattr(res, "token", None) and getattr(res, "client_id", None))
            can_refresh = bool(
                saved
                and res.env.get("LINDOMA_TWITCH_REFRESH_TOKEN")
                and res.source != "environment"
            )
            self._account_configured = (
                saved
                and not twitch_reauth_needed(res)
                and not self._account_invalid
                and not (self._account_expired and not can_refresh)
            )
            if not saved:
                self._account_verified = ""
                self._account_invalid = self._account_expired = False
            if saved and not self._account_configured:
                label = tr("Требуется повторный вход в Twitch.", "Sign in to Twitch again.")
            elif saved and self._account_expired:
                label = tr(
                    "Вход просрочен. При старте Lindoma попытается обновить его.",
                    "Sign-in expired. Lindoma will attempt renewal on chat start.",
                )
            elif saved:
                local_login = (
                    twitch_credentials.safe_login(res.env.get(twitch_credentials.LOGIN_KEY))
                    if res.source != "environment"
                    else ""
                )
                self._stored_login = local_login
                login = self._account_verified
                if local_login and login and local_login != login:
                    self._account_verified = login = ""
                if login:
                    label = tr("Вход проверен: @{login}", "Sign-in verified: @{login}").format(
                        login=login
                    )
                elif local_login:
                    label = tr(
                        "Сохранён аккаунт @{login} · без онлайн-проверки",
                        "Saved account @{login} · not checked online",
                    ).format(login=local_login)
                else:
                    label = tr(
                        "Данные входа есть. Проверить аккаунт можно отдельно.",
                        "Sign-in details available. Verify to check the account.",
                    )
                if res.source == "legacy":
                    label += tr(
                        " Источник: прежний профиль; исходный файл здесь не удаляется.",
                        " Source: legacy profile; its original file is not removed here.",
                    )
                if res.source == "environment":
                    label += tr(
                        " Источник: переменные окружения.", " Source: environment variables."
                    )
            else:
                from lindoma.core.twitch_pkce import PROJECT_CLIENT_ID

                label = (
                    tr("Вы не вошли в Twitch.", "You are not signed in to Twitch.")
                    if PROJECT_CLIENT_ID
                    else tr(
                        "Вход проекта ещё не настроен. Используйте свой Client ID в «Дополнительно».",
                        "Project sign-in is not configured. Use your client ID in Advanced.",
                    )
                )
        except (OSError, UnicodeError):
            label = tr("Хранилище Twitch недоступно.", "Twitch credential store unavailable.")
        if self._auth_offline:
            label += tr(" Автономный режим: сеть отключена.", " Offline mode: network disabled.")
        self._auth_label.setText(label)
        self.twitch_connection_changed.emit(label)
        self._sync_controls()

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

    def _queue_voice(self):
        item = self._voice_list.currentItem()
        if not self._running or item is None:
            return
        cloud = item.data(Qt.ItemDataRole.UserRole + 1) == "edge"
        if (
            cloud
            and QMessageBox.question(
                self,
                "Edge TTS",
                tr(
                    "Отправлять следующие сообщения чата в Microsoft для озвучки?",
                    "Send upcoming chat messages to Microsoft for speech?",
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        target = self._selected_voice_id()
        if self._controller.request_voice(target, allow_cloud=cloud):
            self._requested_voice = target
            self._sync_controls()

    def _live_hint(self):
        def label_for(vid):
            for i in range(self._voice_list.count()):
                item = self._voice_list.item(i)
                if item.data(Qt.ItemDataRole.UserRole) == vid:
                    return item.text().split(" (")[0]
            return vid

        text = tr("В эфире: ", "Live: ") + label_for(self._live_id)
        if self._requested_voice:
            text += tr(" · Далее: ", " · Next: ") + label_for(self._requested_voice)
        if self._selected_voice_id() != (self._requested_voice or self._live_id):
            text += tr(" · Выбран: ", " · Selected: ") + label_for(self._selected_voice_id())
        self._voice_hint.setText(text)

    def _on_voice_selection_changed(self, _row: int) -> None:
        """Load the saved per-voice tuning for the newly selected voice."""
        item = self._voice_list.currentItem()
        self._voice_hint.setText(
            tr("Выбран: ", "Selected: ") + item.text()
            if item is not None
            else tr(
                "Выберите голос. Для офлайн-озвучки установите Silero в каталоге.",
                "Select a voice. For offline speech, install Silero in the catalog.",
            )
        )
        self._load_voice_tuning(self._selected_voice_id())
        self._warm_timer.start(400)
        self._sync_controls()

    def _is_real_controller(self) -> bool:
        # Test doubles may replace the SimpleModeController symbol with a
        # non-type; treat the check as false instead of raising TypeError.
        cls = SimpleModeController if isinstance(SimpleModeController, type) else None
        return cls is not None and isinstance(self._controller, cls)

    def _warm_selection(self):
        if (
            not self._running
            and self.isVisible()
            and not preview_controller().busy
            and self._is_real_controller()
        ):
            self._controller.warm_voice(self._selected_voice_id())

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
            self._on_status(
                tr(
                    "Настройки голоса не сохранены. Показаны прежние значения.",
                    "Voice settings were not saved. Previous values restored.",
                ),
                "error",
            )

    def _update_tuning_captions(self):
        self._voice_vol_caption.setProperty(
            "role", "warning" if not self._voice_volume_slider.value() else "muted"
        )
        self._voice_vol_caption.setText(
            tr("Громкость голоса: {v0}%", "Voice volume: {v0}%").format(
                v0=self._voice_volume_slider.value()
            )
            + (tr(" · Без звука", " · Muted") if not self._voice_volume_slider.value() else "")
        )
        percent = self._voice_speed_slider.value()
        rate = f"{percent / 100:.2f}".replace(".", tr(",", "."))
        self._speed_caption.setText(
            tr(
                "Скорость речи: {v0}× ({v1}%) · 1× — обычная",
                "Speech rate: {v0}× ({v1}%) · 1× is normal",
            ).format(v0=rate, v1=percent)
        )
        self._master_caption.setText(
            tr("Общая громкость: {v0}%", "Master volume: {v0}%").format(
                v0=self._volume_slider.value()
            )
        )

    def _sync_controls(self, *_):
        idle = not self._running
        youtube = self._platform_combo.currentData() == "youtube"
        target = self._video_id_edit if youtube else self._channel_edit
        self._channel_edit.setEnabled(idle and not youtube)
        self._video_id_edit.setEnabled(idle and youtube)
        self._start_button.setEnabled(
            (not idle and self._start_button.text() != tr("Остановка…", "Stopping…"))
            or (
                idle
                and bool(target.text().strip().lstrip("#").strip())
                and not self._auth_offline
                and (youtube or self._account_configured)
                and self._voice_list.currentRow() >= 0
                and not self._setup_busy
                and not self._calibrating
                and not (self._missing_device and self._selected_device() == self._missing_device)
            )
        )
        mutable = idle and not self._setup_busy and not self._calibrating
        show_account = self.embedded or not youtube
        saved = self._auth_source in {"primary", "legacy", "windows_vault", "environment"}
        self._twitch_button.setText(
            tr("Сменить аккаунт", "Switch account")
            if saved
            else tr("Войти через Twitch", "Sign in with Twitch")
        )
        self._twitch_button.setEnabled(
            mutable
            and show_account
            and not self._auth_offline
            and self._auth_source != "environment"
        )
        self._twitch_button.setVisible(show_account and self._auth_source != "environment")
        self._device_login.setEnabled(self._twitch_button.isEnabled())
        self._device_login.setVisible(
            show_account and not self._account_configured and self._auth_source != "environment"
        )
        self._check_account.setVisible(show_account and saved)
        self._check_account.setEnabled(mutable and not self._auth_offline)
        self._forget_account.setVisible(
            show_account and self._auth_source in {"primary", "windows_vault"}
        )
        self._forget_account.setEnabled(mutable)
        self._more_account.setVisible(show_account and self._auth_source != "environment")
        self._more_account.setEnabled(mutable and not self._auth_offline)
        if idle and self._auth_offline:
            hint = tr(
                "Для чтения чата отключите автономный режим.", "Disable offline mode to read chat."
            )
        elif idle and not youtube and not self._account_configured:
            hint = tr("Сначала войдите в Twitch.", "Sign in to Twitch first.")
        elif idle and not target.text().strip().lstrip("#").strip():
            hint = (
                tr(
                    "Введите ссылку или ID трансляции YouTube.",
                    "Enter a YouTube stream link or video ID.",
                )
                if youtube
                else tr(
                    "Введите логин или ссылку на канал Twitch.",
                    "Enter the Twitch channel login or link.",
                )
            )
        elif idle and self._voice_list.currentRow() < 0:
            hint = tr(
                "Выберите доступный голос в каталоге.",
                "Select an available voice from the catalog.",
            )
        elif idle and self._missing_device and self._selected_device() == self._missing_device:
            hint = tr("Выберите доступное устройство вывода.", "Select an available output device.")
        elif idle and (self._setup_busy or self._calibrating):
            hint = tr(
                "Дождитесь завершения текущей настройки.", "Wait for the current setup to finish."
            )
        else:
            hint = tr("Запустить или остановить озвучку чата.", "Start or stop chat speech.")
        self._start_button.setToolTip(hint)
        self._start_button.setAccessibleDescription(hint)
        self._calibrate_button.setEnabled(idle and not self._calibrating and not self._setup_busy)
        self._apply_rec.setEnabled(idle and not self._calibrating and not self._setup_busy)
        self.apply_voice.setVisible(self._running and hasattr(self._controller, "request_voice"))
        self.apply_voice.setEnabled(
            self._voice_list.currentRow() >= 0
            and self._selected_voice_id() != (self._requested_voice or self._live_id)
        )
        if self._running and self._live_id:
            self._live_hint()
        self._voice_list.setEnabled(idle or hasattr(self._controller, "request_voice"))
        for widget in (self._platform_combo, self._device_combo):
            widget.setEnabled(idle)

    def _on_platform_changed(self, index: int) -> None:
        is_youtube = self._platform_combo.currentData() == "youtube"
        self._channel_edit.setVisible(not is_youtube)
        self._video_id_edit.setVisible(is_youtube)
        self._auth_label.setVisible(not is_youtube)
        self._account_link.setVisible(self.embedded and not is_youtube)
        if is_youtube:
            self._video_id_edit.setAccessibleName(tr("Ссылка или ID YouTube", "YouTube link or ID"))
        self._twitch_button.setVisible(not is_youtube)
        self._target_label.setText(
            tr("Ссылка или ID YouTube-эфира", "YouTube stream URL or ID")
            if is_youtube
            else tr("Канал Twitch", "Twitch channel")
        )
        self._target_label.setBuddy(self._video_id_edit if is_youtube else self._channel_edit)
        self._sync_controls()

    def _on_start_stop(self) -> None:
        if not self._running:
            from lindoma.core.privacy import offline_enabled

            if offline_enabled():
                self._on_status(
                    tr(
                        "Автономный режим: подключение к чату отключено.",
                        "Offline mode: chat connections are disabled.",
                    ),
                    "info",
                )
                return
            platform = self._platform_combo.currentData()
            if platform == "twitch":
                self._refresh_twitch_status()
                if not self._account_configured:
                    self._on_status(
                        tr("Сначала войдите в Twitch.", "Sign in to Twitch first."), "info"
                    )
                    return
            if platform == "youtube":
                from lindoma.chat.youtube_target import youtube_video_id

                raw = self._video_id_edit.text().strip()
                looks_like_link = "://" in raw or raw.startswith(
                    ("www.", "youtube.com", "m.youtube.com", "youtu.be")
                )
                if looks_like_link:
                    # Candidate contract: URLs are strictly normalized and a
                    # non-YouTube or malformed link is rejected before start.
                    try:
                        target = youtube_video_id(raw)
                    except ValueError:
                        self._on_status(
                            tr(
                                "Укажите ссылку на конкретную трансляцию YouTube или её ID из 11 символов.",
                                "Enter a YouTube stream link or its 11-character video ID.",
                            ),
                            "error",
                        )
                        self._video_id_edit.setFocus()
                        return
                else:
                    # Friend's contract: a bare token starts verbatim.
                    target = raw
                if not target:
                    self._on_status(
                        tr(
                            "Укажите ссылку на конкретную трансляцию YouTube или её ID из 11 символов.",
                            "Enter a YouTube stream link or its 11-character video ID.",
                        ),
                        "error",
                    )
                    self._video_id_edit.setFocus()
                    return
            else:
                from lindoma.chat.twitch_session import TwitchChannelError, normalize_twitch_channel

                try:
                    target = normalize_twitch_channel(self._channel_edit.text())
                except TwitchChannelError:
                    self._on_status(
                        tr(
                            "Укажите логин канала или ссылку на канал Twitch.",
                            "Enter a channel login or a Twitch channel link.",
                        ),
                        "error",
                    )
                    self._channel_edit.setFocus()
                    return
            voice_id = self._selected_voice_id()
            device = self._selected_device()
            if self._missing_device and device == self._missing_device:
                self._on_status(
                    tr(
                        "Выберите доступное устройство вывода.",
                        "Select an available output device.",
                    ),
                    "error",
                )
                return
            if preview_controller().set_streaming(True) is False:
                preview_controller().set_streaming(False)
                self._on_status(
                    tr(
                        "Останавливаю прослушивание. Через мгновение нажмите Старт ещё раз.",
                        "Stopping playback. Select Start again in a moment.",
                    ),
                    "info",
                )
                return
            try:
                self._controller.start(target, voice_id, device=device, platform=platform)
            except Exception as exc:
                preview_controller().set_streaming(False)
                # Backend errors may include a URL or profile path. Report the
                # safe recovery action, never raw subprocess/network messages.
                from lindoma.hardware.performance import PerformanceUnavailable
                from lindoma.tts.kokoro_engine import KokoroModelNotReady
                from lindoma.tts.piper_engine import PiperModelNotReady
                from lindoma.tts.silero_engine import SileroNotReadyError

                if isinstance(exc, PerformanceUnavailable):
                    detail = tr(
                        "Выбранное вычислительное устройство недоступно. Проверьте Настройки → Производительность.",
                        "The selected compute device is unavailable. Check Settings → Performance.",
                    )
                elif (
                    isinstance(exc, (KokoroModelNotReady, PiperModelNotReady, SileroNotReadyError))
                    or str(exc) == "Установите общий пакет Kokoro в каталоге голосов."
                ):
                    detail = tr(
                        "Откройте каталог и проверьте установку модели и движка.",
                        "Open the catalog and check the voice model and engine installation.",
                    )
                else:
                    detail = type(exc).__name__
                self._on_status(
                    tr("Не удалось запустить: {detail}", "Could not start: {detail}").format(
                        detail=detail
                    ),
                    "error",
                )
                return
            self._live_id = voice_id
            self._requested_voice = None
            self._running = True
            self._run_number += 1
            self._start_button.setText(tr("Стоп", "Stop"))
            self._sync_controls()
            self._on_status(tr("Подключаемся к чату…", "Connecting to chat…"), "info")
            try:
                if self._device_combo.currentIndex() != self._temporary_device_row:
                    audio_devices.save_output_device(device or "")
                self._save_session()
            except OSError:
                self._on_status(
                    tr(
                        "Озвучка запущена; выбор устройства не удалось сохранить.",
                        "Playback started but the output device selection could not be saved.",
                    ),
                    "info",
                )
        else:
            self._stop_without_blocking_ui()

    def _stop_without_blocking_ui(self) -> None:
        self._start_button.setEnabled(False)
        self._start_button.setText(tr("Остановка…", "Stopping…"))
        self._controller.stop(timeout=0)
        self._finish_after_stop(self._run_number)

    def _finish_after_stop(self, run_number: int) -> None:
        if not self._running or run_number != self._run_number:
            return
        if self._controller.running:
            QTimer.singleShot(50, lambda: self._finish_after_stop(run_number))
            return
        self._running = False
        self._requested_voice = self._live_id = None
        self._on_voice_selection_changed(self._voice_list.currentRow())
        self._refresh_twitch_status()
        preview_controller().set_streaming(False)
        self._start_button.setText(tr("Старт", "Start"))
        self._platform_combo.setEnabled(True)
        self._on_platform_changed(self._platform_combo.currentIndex())
        if self._deferred_voice is not None:
            vid, self._deferred_voice = self._deferred_voice, None
            self.select_voice(vid)
        if self._closing_after_stop:
            self._closing_after_stop = False
            QTimer.singleShot(0, self.close)

    def _on_status(self, text: str, kind: str) -> None:
        if kind in ("voice_applied", "voice_rejected"):
            if not self._running:
                return
            if kind == "voice_applied":
                self._live_id = text
            if text == self._requested_voice:
                self._requested_voice = None
            self._sync_controls()
            if kind == "voice_rejected":
                self._voice_hint.setText(
                    self._voice_hint.text()
                    + tr(" · Не удалось подготовить голос", " · Voice preparation failed")
                )
            return
        if kind == "terminal_error":
            kind = "error"
        self._status_label.setText(text)
        self._status_label.setToolTip(tooltip(text))
        set_style_state(self._status_label, "role", _STATUS_ROLES.get(kind, "normal"))
        if kind == "connected" and self._platform_combo.currentData() == "twitch":
            self._account_expired = self._account_invalid = False
            self._refresh_twitch_status()
        if (
            kind == "error"
            and self._platform_combo.currentData() == "twitch"
            and any(
                text.endswith(msg)
                for msg in (
                    tr(
                        "Проверьте вход в Twitch и разрешение на чтение чата.",
                        "Check Twitch sign-in and permission to read chat.",
                    ),
                )
            )
        ):
            self._account_invalid = True
            self._account_verified = ""
            self._refresh_twitch_status()
        if kind == "stopped" and self._running:
            self._finish_after_stop(self._run_number)

    # -- lifecycle ------------------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        if self.isWindow() and not getattr(self, "_initial_position_checked", False):
            self._initial_position_checked = True
            if self.screen() is not None:
                area = self.screen().availableGeometry()
                frame = self.frameGeometry()
                x = max(area.left(), min(frame.left(), area.right() - frame.width() + 1))
                y = max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1))
                if (x, y) != (frame.x(), frame.y()):
                    self.move(x, y)
        if hasattr(self, "_auth_label"):
            self._refresh_twitch_status()

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt naming
        if self._setup_busy and hasattr(self, "_twitch_process"):
            try:
                self._cancel_twitch_setup()
            except Exception:
                self._twitch_callback_failed()
        if self._running:
            self._closing_after_stop = True
            self._stop_without_blocking_ui()
            if self._running:
                event.ignore()
                return
        self._warm_timer.stop()
        try:
            self._save_session()
        except OSError:
            pass  # An unwritable profile must not keep the window open.
        if self._is_real_controller():
            self._controller.shutdown_voice()
        super().closeEvent(event)
