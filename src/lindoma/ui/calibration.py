"""The recommended engine and the measurement behind it."""

from __future__ import annotations

from threading import Thread
from typing import TYPE_CHECKING

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QPushButton, QVBoxLayout, QWidget

from lindoma.hardware import scanner
from lindoma.ui.cards import label, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain, tooltip

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QLabel


def _recommendation(engine: str, reason: str) -> str:
    return tr("рекомендовано: {0} ({1})", "recommended: {0} ({1})").format(engine, reason)


class CalibrationPanel(QWidget):
    """Measures the engines in the background; applying the result is up to the user."""

    notice = pyqtSignal(str, str)
    busy_changed = pyqtSignal()
    apply_requested = pyqtSignal(str)
    measured = pyqtSignal(str, str)
    failed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.busy = False
        self.engine, reason = scanner.current_recommendation()
        self.text: QLabel = plain(label(_recommendation(self.engine, reason), "muted"))
        name_widget(self.text, "recommendation")
        self.start_button = QPushButton(tr("Калибровать", "Calibrate"))
        name_widget(self.start_button, "calibrate")
        self.start_button.setToolTip(
            tooltip(
                tr(
                    "Проверить установленный Piper; Edge — только по выбору. Silero и Kokoro "
                    "не оцениваются. Выбранный голос не изменится.",
                    "Measure installed Piper; optional Edge. Silero and Kokoro are not measured. "
                    "The selected voice does not change.",
                )
            )
        )
        self.cloud = QCheckBox(tr("Проверить также Edge (Microsoft)", "Also test Edge (Microsoft)"))
        self.cloud.setToolTip(
            tr("Отправит тестовую фразу Microsoft", "Sends a fixed test phrase to Microsoft")
        )
        self.start_button.clicked.connect(self.start)
        self.apply_button = QPushButton(tr("Применить рекомендацию", "Apply recommendation"))
        self.apply_button.clicked.connect(lambda: self.apply_requested.emit(self.engine))
        self.measured.connect(self.show_result)
        self.failed.connect(self.show_failure)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.text, self.cloud, self.start_button, self.apply_button):
            layout.addWidget(widget)

    def start(self) -> None:
        if self.busy:
            return
        self._set_busy(busy=True)
        self.notice.emit(tr("Калибрую движки…", "Calibrating the engines…"), "stopped")
        cloud = self.cloud.isChecked()
        self.cloud.setChecked(False)
        Thread(
            target=self._measure, kwargs={"cloud": cloud}, daemon=True, name="lindoma-calibration"
        ).start()

    def _measure(self, *, cloud: bool) -> None:
        try:
            result = scanner.calibrate(internet=True) if cloud else scanner.calibrate()
        except (OSError, RuntimeError, ValueError) as exc:
            self.failed.emit(str(exc))
        else:
            self.measured.emit(result.recommended_engine, result.reason)

    def show_result(self, engine: str, reason: str) -> None:
        self.engine = engine
        self.text.setText(_recommendation(engine, reason))
        self._set_busy(busy=False)
        text = tr("Калибровка завершена: {0} — {1}", "Calibration finished: {0} — {1}")
        self.notice.emit(text.format(engine, reason), "info")

    def show_failure(self, error: str) -> None:
        self._set_busy(busy=False)
        text = tr("Калибровка не удалась: {0}", "Calibration failed: {0}")
        self.notice.emit(text.format(error), "error")

    def _set_busy(self, *, busy: bool) -> None:
        self.busy = busy
        self.busy_changed.emit()

    def set_enabled(self, *, enabled: bool) -> None:
        self.cloud.setEnabled(enabled)
        self.start_button.setEnabled(enabled)
        self.apply_button.setEnabled(enabled)
