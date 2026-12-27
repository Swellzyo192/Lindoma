"""One application-wide audition channel, independent of regenerated voice cards."""

from __future__ import annotations

from threading import Event
from typing import TYPE_CHECKING

from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Callable


class PreviewController(QObject):
    changed = pyqtSignal()
    released = pyqtSignal(object)

    def __init__(self, app: QCoreApplication) -> None:
        super().__init__(app)
        self.released.connect(self.finish)
        self._gain = 0.8
        self._playback = Event()
        self._device: str | None = None
        self._device_chosen = False
        self._owner: object | None = None
        self._event = Event()
        self._interrupt: Callable[[], object] | None = None
        self.streaming = False
        app.aboutToQuit.connect(self.cancel)

    @property
    def busy(self) -> bool:
        return self._owner is not None

    @property
    def playing(self) -> bool:
        return self._playback.is_set()

    def begin(self, owner: object, interrupt: Callable[[], object] | None = None) -> Event | None:
        """GUI thread only. Refuse rather than steal output from another surface."""
        if self.streaming or self.busy:
            return None
        self._owner = owner
        self._event = Event()
        self._interrupt = interrupt
        self.changed.emit()
        return self._event

    def cancel(self, owner: object | None = None) -> None:
        if self._owner is not None and (owner is None or owner is self._owner):
            self._event.set()
            if self._interrupt:
                self._interrupt()

    def finish(self, owner: object) -> None:
        if self._owner is owner:
            self._owner = self._interrupt = None
            self.changed.emit()

    def set_gain(self, value: float) -> None:
        self._gain = min(1.0, max(0.0, float(value)))

    def set_device(self, name: str | None) -> None:
        self._device = name
        self._device_chosen = True

    def set_streaming(self, *, active: bool) -> bool:
        self.streaming = active
        if active:
            self.cancel()
        self.changed.emit()
        return not self.busy

    def play(
        self, audio: bytes, cancel: Event, gain: float = 1.0, output: str | None = None
    ) -> None:
        """Worker thread. ``gain`` is the volume of the voice.

        ``output`` is a device name or "" for the system default; None means the
        device of the stream.

        The master volume is read by the writer once per PCM block.
        """
        from lindoma.core import audio_devices, runtime

        if cancel.is_set():
            return
        desired = output
        if desired is None:
            desired = self._device if self._device_chosen else audio_devices.load_output_device()
        index = None
        if desired:
            index = audio_devices.resolve_device_index(desired, audio_devices.list_output_devices())
            if index is None:
                message = tr(
                    "Выбранный аудиовыход недоступен. Выберите другой выход.",
                    "The selected audio output is unavailable. Select another one.",
                )
                raise RuntimeError(message)
        self._playback.set()
        try:
            if not cancel.is_set():
                runtime.play_wav(
                    audio,
                    volume=gain,
                    device=index,
                    cancel=cancel,
                    strict_device=bool(desired),
                    live_volume=lambda: self._gain,
                )
        finally:
            self._playback.clear()


def preview_controller() -> PreviewController:
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Preview requires a QApplication")
    value = getattr(app, "_lindoma_preview_output", None)
    if value is None:
        value = app._lindoma_preview_output = PreviewController(app)
    return value
