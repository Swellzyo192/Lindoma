"""Nonblocking post-install snapshot: bounded jobs and real Qt heartbeat."""
import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtCore import QEventLoop, QTimer, pyqtSignal
    from PyQt6.QtWidgets import QApplication, QWidget, QComboBox
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "requires Qt")
class SnapshotHeartbeat(unittest.TestCase):
    def test_slow_picker_refresh_is_coalesced_and_gui_stays_live(self):
        from lindoma.ui.voice_picker import VoicePicker
        from lindoma.ui.language_filter import LanguageFilter
        app = QApplication.instance() or QApplication([])
        calls, progress = [], []
        main = threading.get_ident()
        class Registry:
            def filter_voices(self, _):
                calls.append(threading.get_ident())
                time.sleep(.12)
                return []
        class Widget(QWidget):
            _voiceSnapshot = pyqtSignal(object)
            refresh_voices = VoicePicker.refresh_voices
            _finish_scan = VoicePicker._finish_scan
            def _filter_voices(self, *, reset_page=False):
                self.final_thread = threading.get_ident()
                loop.quit()
        widget = Widget()
        widget._registry = Registry()
        widget._scan_busy = widget._scan_dirty = False
        loop = QEventLoop()
        widget.lang_combo = LanguageFilter()
        widget.lang_combo.setParent(widget)
        widget.source_combo = QComboBox(widget)
        from PyQt6.QtCore import Qt
        widget._voiceSnapshot.connect(widget._finish_scan, Qt.ConnectionType.QueuedConnection)
        beat = QTimer()
        beat.timeout.connect(lambda: progress.append(1))
        beat.start(10)
        for _ in range(10):
            widget.refresh_voices()
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        beat.stop()
        self.assertEqual(len(calls), 2)
        self.assertNotIn(main, calls)
        self.assertEqual(widget.final_thread, main)
        self.assertGreater(len(progress), 4)
