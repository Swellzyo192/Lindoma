"""The session card with the master volume and the output device."""

from __future__ import annotations

from typing import Protocol, cast

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import QComboBox, QSizePolicy, QSlider

from lindoma.core import audio_devices
from lindoma.core.session_settings import DEFAULT_MASTER_VOLUME
from lindoma.ui.cards import Card, caption, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.safe_text import tooltip

_NAME_WIDTH = 12


class _Backend(Protocol):
    def list_output_devices(self) -> list[audio_devices.OutputDevice]: ...


_BACKEND = cast("_Backend", audio_devices)


class AudioSection(Card):
    """Keeps a saved device in the list even while it is unplugged."""

    volume_changed = pyqtSignal(int)
    device_changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(tr("Звук", "Audio"))
        self.volume = QSlider(Qt.Orientation.Horizontal)
        name_widget(self.volume, "volume")
        self.volume.setRange(0, 100)
        self.volume.setValue(DEFAULT_MASTER_VOLUME)
        self.volume_caption = caption(tr("Общая громкость", "Master volume"), self.volume)
        self.volume.valueChanged.connect(self._volume_changed)
        self.devices = QComboBox()
        name_widget(self.devices, "output_device")
        # A long device name must not set the minimum width of the window.
        self.devices.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.devices.setMinimumContentsLength(_NAME_WIDTH)
        self.devices.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.devices.setToolTip(
            tooltip(
                tr(
                    "Куда выводить речь: системное устройство, наушники или VB-Cable для OBS",
                    "Where speech is played: system output, headphones or VB-Cable for OBS",
                )
            )
        )
        device_caption = caption(tr("Устройство вывода", "Output device"), self.devices)
        name_widget(device_caption, "device_label")
        self._missing = ""
        self._names: list[str] = []
        self.temporary_row = -1
        self._fill_devices()
        self.devices.currentIndexChanged.connect(self._device_changed)
        preview_controller().set_device(self.selected_device())
        for widget in (self.volume_caption, self.volume, device_caption, self.devices):
            self.body.addWidget(widget)
        self._show_volume()

    # -- volume --------------------------------------------------------------

    def reflect_volume(self, value: int) -> None:
        """Show a volume that another control has already applied."""
        with QSignalBlocker(self.volume):
            self.volume.setValue(value)
        self._show_volume()

    def _volume_changed(self, value: int) -> None:
        self._show_volume()
        self.volume_changed.emit(value)

    def _show_volume(self) -> None:
        text = tr("Общая громкость: {0}%", "Master volume: {0}%")
        self.volume_caption.setText(text.format(self.volume.value()))

    def hide_volume(self) -> None:
        self.volume_caption.hide()
        self.volume.hide()

    # -- output device -------------------------------------------------------

    def _fill_devices(self) -> None:
        self.devices.addItem(
            tr("Системное устройство", audio_devices.DEFAULT_DEVICE_LABEL), userData=None
        )
        self._names = [device.name for device in _BACKEND.list_output_devices()]
        for name in self._names:
            self.devices.addItem(name, name)
        saved = audio_devices.load_output_device()
        if not saved:
            return
        if self.devices.findData(saved) < 0:
            self._missing = saved
            self.temporary_row = self.devices.count()
            self.devices.addItem(
                tr(
                    "Системный выход временно (сохранить прежнее устройство)",
                    "System output for now (keep the saved device)",
                ),
                userData=None,
            )
            unavailable = tr(
                "Недоступно: {0} (выберите другой выход)",
                "Unavailable: {0} (select another output)",
            )
            self.devices.addItem(unavailable.format(saved), saved)
        self.devices.setCurrentIndex(self.devices.findData(saved))

    def _device_changed(self) -> None:
        preview_controller().set_device(self.selected_device())
        self.device_changed.emit()

    def device_names(self) -> list[str]:
        return self._names

    def selected_device(self) -> str | None:
        """Return the device name, or None for the system default."""
        data = self.devices.currentData()
        return str(data) if data else None

    @property
    def unavailable(self) -> bool:
        """Tell whether the selected device is unplugged."""
        return bool(self._missing) and self.selected_device() == self._missing

    def save_device(self) -> None:
        """Save the choice, unless it only stands in for an unplugged device."""
        if self.devices.currentIndex() != self.temporary_row:
            audio_devices.save_output_device(self.selected_device() or "")
