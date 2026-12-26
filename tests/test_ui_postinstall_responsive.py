"""Nonblocking post-install snapshot: bounded jobs and real Qt heartbeat."""
import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "requires Qt")
class SnapshotHeartbeat(unittest.TestCase):
    def test_slow_picker_refresh_is_coalesced_and_gui_stays_live(self):
        from lindoma.ui.voice_picker import VoicePicker
        from lindoma.voices.registry import VoiceRegistry
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        app = QApplication.instance() or QApplication([])
        calls, progress, delivered = [], [], []
        main = threading.get_ident()

        def slow_scan(_registry, _filters):
            calls.append(threading.get_ident())
            time.sleep(.12)
            return []

        with TemporaryDirectory() as tmp, patch.object(VoiceRegistry, "filter_voices", slow_scan):
            # Exercise the real picker, including its initial asynchronous scan
            # and any status controls shown while the scan is in progress.
            widget = VoicePicker(VoiceRegistry(cache_dir=tmp))
            def received(_rows):
                delivered.append(threading.get_ident())
            from PyQt6.QtCore import Qt
            widget._jobs.snapshot.connect(received, Qt.ConnectionType.QueuedConnection)
            beat = QTimer()
            beat.timeout.connect(lambda: progress.append(1))
            beat.start(10)
            try:
                for _ in range(10):
                    widget.refresh_voices()
                deadline = time.monotonic() + 3
                while len(delivered) < 2 and time.monotonic() < deadline:
                    app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 25)
                    time.sleep(.005)
                self.assertEqual(len(calls), 2)
                self.assertNotIn(main, calls)
                self.assertEqual(delivered, [main, main])
                self.assertFalse(widget._scan_busy)
                self.assertGreater(len(progress), 4)
            finally:
                beat.stop()
                widget.close()
