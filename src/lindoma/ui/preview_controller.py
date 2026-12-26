"""One application-wide audition channel, independent of regenerated voice cards."""

from __future__ import annotations

from threading import Event

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from lindoma.ui.i18n import tr

_UNBOUND = object()


class PreviewController(QObject):
    changed = pyqtSignal()
    released = pyqtSignal(object)

    def __init__(self, app):
        super().__init__(app)
        self.released.connect(self.finish)
        self._gain = 0.8
        self._playback = Event()
        self._device = _UNBOUND
        self._owner = None
        self._event = None
        self._interrupt = None
        self.streaming = False
        app.aboutToQuit.connect(self.cancel)

    @property
    def busy(self):
        return self._owner is not None

    @property
    def playing(self):
        return self._playback.is_set()

    def workspace(self):
        ref = getattr(self, "stream_window", None)
        return ref() if ref else None

    def begin(self, owner, interrupt=None):
        """GUI thread only. Refuse rather than steal output from another surface."""
        if self.streaming or self.busy:
            return None
        self._owner = owner
        self._event = Event()
        self._interrupt = interrupt
        self.changed.emit()
        return self._event

    def cancel(self, owner=None):
        if self._owner is not None and (owner is None or owner is self._owner):
            self._event.set()
            if self._interrupt:
                self._interrupt()

    def finish(self, owner):
        if self._owner is owner:
            self._owner = self._event = self._interrupt = None
            self.changed.emit()

    def set_gain(self, value):
        self._gain = min(1.0, max(0.0, float(value)))

    def set_device(self, name):
        self._device = name
        self.changed.emit()

    def inherited_device(self, saved):
        return saved if self._device is _UNBOUND else self._device

    def set_streaming(self, active):
        self.streaming = bool(active)
        if active:
            self.cancel()
        self.changed.emit()
        return not self.busy

    def play(self, audio, cancel, *, gain_scale=1.0, device_name=_UNBOUND, on_first_write=None):
        """Worker thread. Live gain sampled by native writer once per PCM block."""
        from lindoma.core import audio_devices, runtime

        if cancel.is_set():
            return
        gain_scale = min(1.0, max(0.0, float(gain_scale)))
        desired = self._device if device_name is _UNBOUND else device_name
        if desired is _UNBOUND:
            desired = audio_devices.load_output_device()
        index = None
        if desired:
            index = audio_devices.resolve_device_index(desired, audio_devices.list_output_devices())
            if index is None:
                raise RuntimeError(
                    tr(
                        "Выбранный аудиовыход недоступен. Выберите другой выход.",
                        "The selected audio output is unavailable. Choose another device.",
                    )
                )
        self._playback.set()
        try:
            if not cancel.is_set():
                timing = {"on_first_write": on_first_write} if on_first_write is not None else {}
                runtime.play_wav(
                    audio,
                    volume=1.0,
                    device=index,
                    cancel=cancel,
                    strict_device=bool(desired),
                    live_volume=lambda: self._gain * gain_scale,
                    **timing,
                )
        finally:
            self._playback.clear()


def preview_controller():
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Preview requires a QApplication")
    value = getattr(app, "_lindoma_preview_output", None)
    if value is None:
        value = app._lindoma_preview_output = PreviewController(app)
    return value
