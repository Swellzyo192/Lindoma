"""Voice, rate, volume and output of the test chat; the stream keeps its own."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QSlider, QWidget

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.core.voice_options import find_engine_name
from lindoma.core.voice_settings import get_voice_tuning
from lindoma.tts.silero_engine import SILERO_VOICE_IDS
from lindoma.ui.cards import Card, caption, label, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.speed_control import rate_row, rate_slider, rate_text
from lindoma.user_paths import current
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from lindoma.ui.simple_mode import SimpleModeWindow

_NAME_WIDTH = 12
# Hundredths of a percent: the smallest volume of the test.
_VOLUME_STEPS = 100


def _choice(name: str) -> QComboBox:
    box = QComboBox()
    name_widget(box, name)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(_NAME_WIDTH)
    return box


def _refill(box: QComboBox, stream: str, options: list[tuple[str, str]]) -> None:
    """List the options after the choice of the stream, whose data is None."""
    chosen = cast("str | None", box.currentData())
    with QSignalBlocker(box):
        box.clear()
        box.addItem(tr("Как в стриме: {0}", "As in the stream: {0}").format(stream), None)
        for text, value in options:
            box.addItem(text, value)
        box.setCurrentIndex(max(0, box.findData(chosen)) if chosen is not None else 0)


class PhraseSettings(Card):
    """Starts from the values of the stream and never writes them back."""

    voice_changed = pyqtSignal()
    save_failed = pyqtSignal()

    def __init__(self, session: SimpleModeWindow) -> None:
        super().__init__(tr("Голос и звук теста", "Voice and sound of the test"))
        self._session = session
        # Until the user moves a slider, the saved values of the voice apply.
        self._own_tuning = False
        self._own_volume = False
        self.voice = _choice("test-voice")
        self.device = _choice("test-device")
        self.cloud_note = label(
            tr(
                "Облачный голос: текст отправляется в Microsoft.",
                "Cloud voice: the text is sent to Microsoft.",
            ),
            "muted",
        )
        self.mixed = QCheckBox(
            tr("Английские слова по-русски (тест)", "English with a Russian accent (test)")
        )
        name_widget(self.mixed, "test-mixed-ru-en")
        self.mixed.setToolTip(
            tr(
                "Приближённое произношение без перевода и без сети. Только Silero v5.6 RU.",
                "Approximate offline pronunciation, not translation. Silero v5.6 RU only.",
            )
        )
        self.mixed.setChecked(
            read_settings(current().settings_file).get("test_mixed_ru_en") is True
        )
        self.mixed.toggled.connect(self._save_mixed)
        self.speed = rate_slider()
        name_widget(self.speed, "test-speed")
        self.speed_caption = caption(tr("Скорость речи", "Speech rate"), self.speed)
        self.volume = QDoubleSpinBox()
        name_widget(self.volume, "test-volume")
        self.volume.setRange(1 / _VOLUME_STEPS, 100)
        self.volume.setDecimals(2)
        self.volume.setSuffix(" %")
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(1, 100 * _VOLUME_STEPS)
        self.volume_slider.setPageStep(10 * _VOLUME_STEPS)
        self._setup_ui()
        self.voice.currentIndexChanged.connect(self._change_voice)
        self.speed.valueChanged.connect(self._tune)
        self.volume.valueChanged.connect(self._tune_volume)
        self.volume_slider.valueChanged.connect(self._slide_volume)

    def _setup_ui(self) -> None:
        volume_text = tr("Громкость теста", "Volume of the test")
        self.volume.setAccessibleName(volume_text)
        volume_row = QHBoxLayout()
        volume_row.addWidget(self.volume_slider, 1)
        volume_row.addWidget(self.volume)
        rows: tuple[QWidget, ...] = (
            caption(tr("Голос", "Voice"), self.voice),
            self.voice,
            self.cloud_note,
            self.mixed,
            self.speed_caption,
            rate_row(self.speed),
            caption(volume_text, self.volume_slider),
        )
        for widget in rows:
            self.body.addWidget(widget)
        self.body.addLayout(volume_row)
        self.body.addWidget(caption(tr("Устройство вывода", "Output device"), self.device))
        self.body.addWidget(self.device)

    @property
    def voice_id(self) -> str:
        return cast("str | None", self.voice.currentData()) or self._session.voice.selected_id()

    @property
    def voice_name(self) -> str:
        own = self.voice.currentData() is not None
        return self.voice.currentText() if own else self._session.voice.selected_name()

    @property
    def output(self) -> str | None:
        """Return a device name, "" for the system default or None for that of the stream."""
        return cast("str | None", self.device.currentData())

    def refresh(self) -> None:
        _refill(self.voice, self._session.voice.selected_name(), self._session.voice.choices())
        devices = [(name, name) for name in self._session.audio.device_names()]
        system = (tr("Системное устройство", "System default"), "")
        _refill(self.device, self._session.audio.devices.currentText(), [system, *devices])
        self._show_voice()

    def _change_voice(self) -> None:
        self._own_tuning = False
        self._show_voice()
        self.voice_changed.emit()

    def _save_mixed(self) -> None:
        enabled = self.mixed.isChecked()
        try:
            update_settings(
                current().settings_file, lambda data: data.update(test_mixed_ru_en=enabled)
            )
        except OSError:
            with QSignalBlocker(self.mixed):
                self.mixed.setChecked(not enabled)
            self.save_failed.emit()

    def _show_voice(self) -> None:
        self.mixed.setVisible(self.voice_id in SILERO_VOICE_IDS)
        self.cloud_note.setVisible(ENGINES[find_engine_name(self.voice_id)].cloud)
        if not self._own_tuning:
            tuning = get_voice_tuning(self.voice_id)
            with QSignalBlocker(self.speed), QSignalBlocker(self.volume):
                self.speed.setValue(round(tuning.speed * 100))
                if not self._own_volume:
                    self.volume.setValue(tuning.volume * 100)
        self._show_tuning()

    def _slide_volume(self, value: int) -> None:
        self.volume.setValue(value / _VOLUME_STEPS)

    def _tune_volume(self) -> None:
        self._own_volume = True
        self._tune()

    def _tune(self) -> None:
        self._own_tuning = True
        self._show_tuning()

    def _show_tuning(self) -> None:
        with QSignalBlocker(self.volume_slider):
            self.volume_slider.setValue(round(self.volume.value() * _VOLUME_STEPS))
        self.speed_caption.setText(
            tr("Скорость речи: {0}", "Speech rate: {0}").format(rate_text(self.speed.value()))
        )
