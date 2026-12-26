"""One application-wide audition channel, independent of regenerated voice cards."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, TypedDict, cast
from weakref import ReferenceType

if TYPE_CHECKING:
    from lindoma.ui.simple_mode import SimpleModeWindow

from threading import Event
from lindoma.ui.i18n import tr
from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

class _UnboundDevice:
    """Identity sentinel for the inherited device selection."""


_UNBOUND = _UnboundDevice()


class _WriteTiming(TypedDict, total=False):
    on_first_write: Callable[[], None]


class PreviewController(QObject):
    stream_window: ReferenceType[SimpleModeWindow]

    changed = pyqtSignal()
    released = pyqtSignal(object)

    def __init__(self, app: QCoreApplication) -> None:
        super().__init__(app)
        self.released.connect(self.finish)
        self._gain = 0.8
        self._playback = Event()
        self._device: str | None | _UnboundDevice = _UNBOUND
        self._owner: object | None = None
        self._event: Event | None = None
        self._interrupt: Callable[[], None] | None = None
        self.streaming = False
        app.aboutToQuit.connect(self.cancel)

    @property
    def busy(self) -> bool:
        return self._owner is not None

    @property
    def playing(self) -> bool:
        return self._playback.is_set()

    def workspace(self) -> SimpleModeWindow | None:
        ref = getattr(self, "stream_window", None)
        return ref() if ref else None

    def begin(self, owner: object, interrupt: Callable[[], None] | None=None) -> Event | None:
        """GUI thread only. Refuse rather than steal output from another surface."""
        if self.streaming or self.busy:
            return None
        self._owner = owner
        self._event = Event()
        self._interrupt = interrupt
        self.changed.emit()
        return self._event

    def cancel(self, owner: object | None=None) -> None:
        if self._owner is not None and (owner is None or owner is self._owner):
            self._event.set()
            if self._interrupt:
                self._interrupt()

    def finish(self, owner: object) -> None:
        if self._owner is owner:
            self._owner = self._event = self._interrupt = None
            self.changed.emit()

    def set_gain(self, value: float) -> None:
        self._gain = min(1.0, max(0.0, float(value)))

    def set_device(self, name: str | None) -> None:
        self._device = name
        self.changed.emit()

    def inherited_device(self, saved: str | None) -> str | None:
        return saved if self._device is _UNBOUND else cast(str | None, self._device)

    def set_streaming(self, active: bool) -> bool:
        self.streaming = bool(active)
        if active:
            self.cancel()
        self.changed.emit()
        return not self.busy

    def play(self, audio: bytes, cancel: Event, *, gain_scale: float=1.0, device_name: str | None | _UnboundDevice=_UNBOUND, on_first_write: Callable[[], None] | None=None) -> None:
        """Worker thread; device_name accepts a device name, None, or _UNBOUND.

        Live gain is sampled by the native writer once per PCM block.
        """
        from lindoma.core import audio_devices, runtime

        if cancel.is_set():
            return
        gain_scale = min(1.0, max(0.0, float(gain_scale)))
        desired = self._device if device_name is _UNBOUND else device_name
        if desired is _UNBOUND:
            desired = audio_devices.load_output_device()
        index = None
        if desired:
            index = audio_devices.resolve_device_index(cast(str, desired), audio_devices.list_output_devices())
            if index is None:
                raise RuntimeError(tr("Выбранный аудиовыход недоступен. Выберите другой выход.", "The selected audio output is unavailable. Choose another device."))
        self._playback.set()
        try:
            if not cancel.is_set():
                timing: _WriteTiming = {"on_first_write": on_first_write} if on_first_write is not None else {}
                runtime.play_wav(audio, volume=1.0, device=index, cancel=cancel,
                                 strict_device=bool(desired), live_volume=lambda: self._gain * gain_scale, **timing)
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
