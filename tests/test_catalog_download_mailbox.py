import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.core import model_transport as mt
from lindoma.core.download_job import DownloadMailbox


class DownloadLifecycle(unittest.TestCase):
    def test_suspended_consumer_has_one_snapshot_and_terminal(self):
        class Fast(DownloadMailbox):
            def run(self):
                self._on_stage("model", "test.pt")
                for i in range(100000):
                    self._on_progress(i / 999.99, i, 99999)
                self._on_stage("verify", "fixture")
                self._on_progress(100, 0, 0)

        job = Fast()
        job.start()
        self.assertTrue(job._done.wait(4))
        self.assertEqual(job.snapshot(), ((100.0, 0.0, 0.0), ("verify", "fixture")))
        self.assertIsNone(job.error)
        self.assertTrue(job._worker.daemon)

    def test_cancel_does_not_wait_on_worker(self):
        started, release = threading.Event(), threading.Event()

        class Stuck(DownloadMailbox):
            def run(self):
                started.set()
                release.wait(5)
                if self.isInterruptionRequested():
                    raise InterruptedError

        job = Stuck()
        job.start()
        self.assertTrue(started.wait(1))
        start = time.monotonic()
        job.requestInterruption()
        self.assertLess(time.monotonic() - start, 0.1)
        self.assertFalse(job._done.is_set())
        release.set()
        self.assertTrue(job._done.wait(1))
        self.assertIsNotNone(job.error)

    def test_only_pinned_installer_gets_slow_transfer_budget(self):
        import hashlib

        data = b"fixture"
        digest = hashlib.sha256(data).hexdigest()
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def run(extended, name):
            # Literal monotonic values emulate 5 minutes passing before the first byte.
            clock = iter((0.0, 300.0, 300.0, 300.0, 300.0))
            with patch.object(mt.time, "monotonic", side_effect=lambda: next(clock)):
                return mt.stream_artifact(
                    "https://models.silero.ai/model",
                    tmp / name,
                    origins=frozenset({"models.silero.ai"}),
                    max_bytes=128 * 1024**2,
                    expected_sha256=digest,
                    pinned_runtime_transfer=extended,
                    url_opener=lambda _: io.BytesIO(data),
                )

        with self.assertRaisesRegex(mt.DownloadError, "deadline"):
            run(False, "generic")
        self.assertEqual(run(True, "pinned"), len(data))
        with self.assertRaisesRegex(ValueError, "pinned"):
            mt.stream_artifact(
                "https://example.com/model",
                tmp / "bad",
                origins=frozenset({"example.com"}),
                pinned_runtime_transfer=True,
                expected_sha256=digest,
            )


class QtHeartbeat(unittest.TestCase):
    def test_timer_survives_transfer_flood_and_completion_is_unique(self):
        try:
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication

            from lindoma.ui import voice_catalog as vc
        except ModuleNotFoundError as e:
            self.skipTest("Qt GUI dependencies unavailable: " + str(e.name))
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        manager = vc._CatalogDownloads(app)
        ticks, progress, finished = [], [], []
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start()
        self.addCleanup(timer.stop)
        self.addCleanup(manager._shutdown)

        def run(worker):
            worker._on_stage("model", "fixture.pt")
            for n in range(10):
                for i in range(10000):
                    worker._on_progress(n * 10 + i / 1000, i, 10000)
                time.sleep(0.025)
            worker._on_progress(100, 0, 0)

        manager.progress.connect(lambda *args: progress.append(args))
        manager.completed.connect(lambda *args: finished.append(args))
        with patch.object(vc._DownloadThread, "run", run):
            key = (Path("fixture"), vc._SILERO_PACK)
            self.assertTrue(manager.start(key, None))
            self.assertFalse(manager.start(key, None))
            deadline = time.monotonic() + 3
            while not finished and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.003)
            self.assertEqual(finished, [(key, None)])
            self.assertEqual(manager.last_result(key), (True, None))
            self.assertTrue(1 <= len(progress) < 20)
            self.assertGreater(len(ticks), 4)
