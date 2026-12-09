"""Simple-mode window — "канал -> голос -> громкость -> Старт" (step 6).

Five core widgets — channel field, voice list, volume slider, start/stop
button, status line — plus the step-8 recommendation line and «Калибровать»
button. All pipeline logic lives in
``voxforge.core.runtime.SimpleModeController``; this window only wires the
widgets to it and marshals status callbacks onto the Qt thread via a
QObject signal bridge. The recommendation line shows the engine picked by
:func:`voxforge.hardware.scanner.current_recommendation` and is refreshed by
the calibrate button, which runs a real measurement in the background.
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from voxforge.core.runtime import CURATED_VOICES, DEFAULT_VOICE, SimpleModeController
from voxforge.hardware import scanner

_STATUS_COLORS = {
    "error": "#d13438",
    "playing": "#2ecc71",
    "stopped": "#bf8f00",
}


class _StatusBridge(QObject):
    """Marshals controller-thread status callbacks onto the Qt thread."""

    status = pyqtSignal(str, str)


class _CalibrateBridge(QObject):
    """Marshals background-calibration results onto the Qt thread."""

    finished = pyqtSignal(str, str, str)


class SimpleModeWindow(QMainWindow):
    """Simple mode: one window, five core widgets + recommendation/calibrate."""

    def __init__(self, controller: SimpleModeController | None = None) -> None:
        super().__init__()
        self._running = False
        self._bridge = _StatusBridge()
        self._bridge.status.connect(self._on_status)
        self._bridge_cal = _CalibrateBridge()
        self._bridge_cal.finished.connect(self._on_calibrate_done)
        if controller is None:
            controller = SimpleModeController(
                on_status=lambda text, kind: self._bridge.status.emit(text, kind)
            )
        self._controller = controller
        self._setup_ui()

    # -- UI -----------------------------------------------------------------

    def _setup_ui(self) -> None:
        self.setWindowTitle("VoxForge — простой режим")
        self.resize(430, 340)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 14, 16, 14)

        # 1. Channel field
        self._channel_edit = QLineEdit()
        self._channel_edit.setObjectName("channel")
        self._channel_edit.setPlaceholderText("Канал Twitch (например, olezha611)")
        self._channel_edit.setText("olezha611")
        self._channel_edit.setToolTip("Канал, из которого читать чат")

        # 2. Voice list (curated 5-10, Piper default; edge voices included)
        self._voice_list = QListWidget()
        self._voice_list.setObjectName("voice_list")
        for option in CURATED_VOICES:
            item = QListWidgetItem(option.label)
            item.setData(Qt.ItemDataRole.UserRole, option.id)
            self._voice_list.addItem(item)
        self._select_default_voice()

        # 3. Volume slider
        self._volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._volume_slider.setObjectName("volume")
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setValue(80)
        self._volume_slider.setToolTip("Громкость воспроизведения")
        self._volume_slider.valueChanged.connect(self._on_volume_changed)

        # 4. Start/stop button
        self._start_button = QPushButton("Старт")
        self._start_button.setObjectName("start_stop")
        self._start_button.setToolTip("Запустить/остановить озвучку чата")
        self._start_button.clicked.connect(self._on_start_stop)

        # 5. Status line
        self._status_label = QLabel("Готов. Укажите канал и нажмите «Старт».")
        self._status_label.setObjectName("status")
        self._status_label.setWordWrap(True)

        # 6. Recommendation line + calibrate button (step 8)
        self._rec_label = QLabel("")
        self._rec_label.setObjectName("recommendation")
        self._rec_label.setWordWrap(True)
        self._calibrate_button = QPushButton("Калибровать")
        self._calibrate_button.setObjectName("calibrate")
        self._calibrate_button.setToolTip(
            "Измерить RTF / RAM / задержку реальных движков и выбрать дефолт"
        )
        self._calibrate_button.clicked.connect(self._on_calibrate)
        rec_row = QHBoxLayout()
        rec_row.setSpacing(8)
        rec_row.addWidget(self._rec_label, 1)
        rec_row.addWidget(self._calibrate_button, 0)

        layout.addWidget(self._channel_edit)
        layout.addWidget(self._voice_list)
        layout.addWidget(self._volume_slider)
        layout.addWidget(self._start_button)
        layout.addLayout(rec_row)
        layout.addWidget(self._status_label)

        self.setCentralWidget(central)
        self._refresh_recommendation()

    def _select_default_voice(self) -> None:
        for row in range(self._voice_list.count()):
            item = self._voice_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == DEFAULT_VOICE:
                self._voice_list.setCurrentRow(row)
                return

    # -- recommendation / calibration (step 8) -------------------------------

    def _refresh_recommendation(self) -> None:
        """Show the stored (or default) engine recommendation."""
        engine, reason = scanner.current_recommendation()
        self._rec_label.setText(f"рекомендовано: {engine} ({reason})")

    def _on_calibrate(self) -> None:
        """Run a real calibration in the background, then update the default."""
        self._calibrate_button.setEnabled(False)
        self._status_label.setText("Калибрую движки…")
        self._status_label.setStyleSheet("")

        def _work() -> None:
            try:
                cal = scanner.calibrate()
                engine, reason = cal.recommended_engine, cal.reason
                self._bridge_cal.finished.emit(
                    f"рекомендовано: {engine} ({reason})",
                    f"Калибровка завершена: {engine} — {reason}",
                    "stopped",
                )
            except Exception as exc:  # noqa: BLE001 — surfaced in the status line
                self._bridge_cal.finished.emit(
                    self._rec_label.text(),
                    f"Калибровка не удалась: {exc}",
                    "error",
                )

        threading.Thread(target=_work, daemon=True).start()

    def _on_calibrate_done(self, rec_text: str, status_text: str, kind: str) -> None:
        self._rec_label.setText(rec_text)
        self._calibrate_button.setEnabled(True)
        self._on_status(status_text, kind)

    # -- wiring ---------------------------------------------------------------

    def _selected_voice_id(self) -> str:
        item = self._voice_list.currentItem()
        if item is not None:
            voice_id = item.data(Qt.ItemDataRole.UserRole)
            if voice_id:
                return str(voice_id)
        return DEFAULT_VOICE

    def _on_volume_changed(self, value: int) -> None:
        self._controller.set_volume(value / 100.0)

    def _on_start_stop(self) -> None:
        if not self._running:
            channel = self._channel_edit.text().strip()
            voice_id = self._selected_voice_id()
            try:
                self._controller.start(channel, voice_id)
            except Exception as exc:
                self._on_status(f"Не удалось запустить: {exc}", "error")
                return
            self._running = True
            self._start_button.setText("Стоп")
            self._channel_edit.setEnabled(False)
            self._voice_list.setEnabled(False)
        else:
            self._controller.stop()
            self._running = False
            self._start_button.setText("Старт")
            self._channel_edit.setEnabled(True)
            self._voice_list.setEnabled(True)

    def _on_status(self, text: str, kind: str) -> None:
        self._status_label.setText(text)
        color = _STATUS_COLORS.get(kind)
        self._status_label.setStyleSheet(f"color: {color};" if color else "")
        if kind == "stopped" and self._running:
            # The controller finished or failed on its own — reset the button.
            self._running = False
            self._start_button.setText("Старт")
            self._channel_edit.setEnabled(True)
            self._voice_list.setEnabled(True)

    # -- lifecycle ------------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt naming
        if self._running:
            self._controller.stop()
            self._running = False
        super().closeEvent(event)
