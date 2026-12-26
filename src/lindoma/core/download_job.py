"""Non-Qt lifecycle and latest-only progress for a single background install."""

from threading import Event, Lock, Thread


class DownloadMailbox:
    def __init__(self):
        self._stop = Event()
        self._done = Event()
        self._lock = Lock()
        self._progress = (0.0, 0.0, 0.0)
        self._stage = None
        self.error = None
        self._worker = Thread(target=self._entry, name="lindoma-model-transfer", daemon=True)

    def start(self):
        self._worker.start()

    def _entry(self):
        try:
            self.run()
            if self.error is None:
                self._on_progress(100, 0, 0)
        except BaseException:
            # Even an unexpected worker termination is a failure, never "installed".
            self.error = "Installation interrupted"
        finally:
            self._done.set()

    def requestInterruption(self):
        self._stop.set()

    def isInterruptionRequested(self):
        return self._stop.is_set()

    def _on_progress(self, percent, downloaded, total):
        with self._lock:
            self._progress = (float(percent), float(downloaded), float(total))

    def _on_stage(self, stage, component):
        with self._lock:
            self._stage = (stage, component)
            self._progress = (self._progress[0], 0.0, 0.0)

    def snapshot(self):
        with self._lock:
            return self._progress, self._stage
