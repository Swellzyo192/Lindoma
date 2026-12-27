from pathlib import Path
import tempfile
import unittest
from lindoma.core.build_identity import portable_build_id
from lindoma.user_paths import UserDataPaths


class ConnectionNavigation(unittest.TestCase):
    def test_build_identity_bounded_private_free(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            paths = UserDataPaths(td, True)
            info = Path(td) / "BUILD_INFO.json"
            info.write_text(json.dumps({"version": "0.5.0", "source_sha256": "a"*64, "private": "do not show"}))
            self.assertEqual(portable_build_id(paths), "Lindoma 0.5.0 · " + "a"*12)
            info.write_text("x"*8193)
            self.assertIsNone(portable_build_id(paths))
            self.assertIsNone(portable_build_id(UserDataPaths(td, False)))

    def test_shared_auth_navigation_and_no_secrets_in_panel(self):
        ui = Path(__file__).resolve().parents[1] / "src/lindoma/ui"
        main = (ui / "main_window.py").read_text(encoding="utf-8")
        self.assertIn("self.connections.twitch_requested.connect(self._open_twitch)", main)
        self.assertIn("self._appearance_window.connections.twitch_requested.connect(self._open_twitch)", main)
        self.assertIn("self._simple_window.open_twitch_connection()", main)
        self.assertNotIn("access_token", (ui / "appearance.py").read_text(encoding="utf-8"))

    def test_connections_panel_navigation_does_not_change_live_state(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.appearance import ConnectionsPanel
        app = QApplication.instance() or QApplication([])
        widget = ConnectionsPanel()
        chat = widget.chat.text()
        opened = []
        widget.twitch_requested.connect(lambda: opened.append("twitch"))
        widget.youtube_requested.connect(lambda: opened.append("youtube"))
        widget.set_account("configured")
        widget.twitch.click()
        widget.youtube.click()
        self.assertEqual(opened, ["twitch", "youtube"])
        self.assertEqual(widget.chat.text(), chat)
        widget.close()
        app.processEvents()

    def test_settings_sections_keyboard_and_deep_link_sync(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.appearance import AppearanceDialog
        app = QApplication.instance() or QApplication([])
        dialog = AppearanceDialog()
        dialog.resize(520, 390)
        dialog.show()
        app.processEvents()
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QComboBox
        self.assertIsNone(dialog.findChild(QComboBox, "settings-section"))
        self.assertEqual(len(dialog.nav_buttons), dialog.stack.count())
        self.assertEqual(dialog.stack.count(), 5)
        self.assertTrue(dialog.navigation.isVisible())
        for index, category in enumerate(("general", "chat", "voice", "performance", "diagnostics")):
            button = dialog.nav_buttons[index]
            self.assertTrue(button.isVisible())
            self.assertTrue(button.accessibleName())
            self.assertFalse(button.icon().isNull())
            self.assertEqual(button.text(), "")
            button.setFocus()
            QTest.keyClick(button, Qt.Key.Key_Space)
            app.processEvents()
            self.assertEqual(dialog.stack.currentIndex(), index)
            self.assertEqual(dialog.category, category)
            self.assertTrue(button.isChecked())
        dialog.navigate("voice", "effects")
        app.processEvents()
        self.assertEqual(dialog.stack.currentIndex(), 2)
        self.assertTrue(dialog.nav_buttons[2].isChecked())
        self.assertTrue(dialog.active_scroll.widget().isAncestorOf(dialog.plugins))
        dialog.resize(1050, 650)
        app.processEvents()
        self.assertTrue(dialog.navigation.isVisible())
        self.assertTrue(all(b.text() == b.accessibleName() and not b.icon().isNull()
                            for b in dialog.nav_buttons))
        QTest.mouseClick(dialog.nav_buttons[1], Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.category, "chat")
        self.assertTrue(dialog.nav_buttons[1].isChecked())
        dialog.close()
