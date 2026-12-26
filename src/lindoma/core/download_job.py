"""Non-Qt lifecycle and latest-only progress for a single background install."""

from __future__ import annotations

from typing import TYPE_CHECKING
from threading import Event, Lock, Thread


class DownloadMailbox:
    if TYPE_CHECKING:
        def run(self) -> None: ...

    def __init__(self) -> None:
        self._stop = Event()
        self._done = Event()
        self._lock = Lock()
        self._progress = (0., 0., 0.)
        self._stage: tuple[str, str] | None = None
        self.error: str | None = None
        self._worker = Thread(target=self._entry, name="lindoma-model-transfer", daemon=True)

    def start(self) -> None:
        self._worker.start()

    def _entry(self) -> None:
        try:
            self.run()
            if self.error is None:
                self._on_progress(100, 0, 0)
        except BaseException:
            # Even an unexpected worker termination is a failure, never "installed".
            self.error = "Installation interrupted"
        finally:
            self._done.set()

    def requestInterruption(self) -> None:
        self._stop.set()

    def isInterruptionRequested(self) -> bool:
        return self._stop.is_set()

    def _on_progress(self, percent: float, downloaded: float, total: float) -> None:
        with self._lock:
            self._progress = (float(percent),float(downloaded),float(total))

    def _on_stage(self, stage: str, component: str) -> None:
        with self._lock:
            self._stage = (stage,component)
            self._progress = (self._progress[0],0.,0.)

    def snapshot(self) -> tuple[tuple[float, float, float], tuple[str, str] | None]:
        with self._lock:
            return self._progress, self._stage
