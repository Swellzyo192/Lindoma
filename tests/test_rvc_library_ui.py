"""Integration edges for the optional RVC library tab."""

import os
import unittest
from unittest.mock import patch


class LibraryUi(unittest.TestCase):
    def test_tab_tracks_persisted_enabled(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication, QTabWidget, QWidget
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from types import SimpleNamespace

        from lindoma.plugins.audio import AudioPluginSettings
        from lindoma.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        host = SimpleNamespace(
            rvc_library=None, tabs=QTabWidget(), manual_chat=QWidget(), _rvc_selected=lambda: None
        )
        with (
            patch("lindoma.plugins.audio.read_plugin_settings") as read,
            patch("lindoma.ui.rvc_voice_library.RvcVoiceLibrary.refresh"),
        ):
            for flag, count in [(False, 0), (True, 1), (True, 1), (False, 0)]:
                read.return_value = AudioPluginSettings(enabled=flag)
                MainWindow._sync_rvc_tab(host)
                self.assertEqual(host.tabs.count(), count)
        app.processEvents()
