"""Regression tests for the explicit local conversion UI; never starts the service."""
import unittest
from unittest.mock import Mock, patch


class SettingsEntry(unittest.TestCase):
    def test_settings_tab_is_reachable(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.main_window import MainWindow
        from lindoma.ui.plugin_settings import PluginSettingsPanel
        from lindoma.core.runtime import SimpleModeController
        from lindoma.ui.i18n import tr
        from lindoma.user_paths import current
        app = QApplication.instance() or QApplication([])
        registry = Mock(languages=[], available_sources=[])
        registry.filter_voices.return_value = []
        with patch.object(SimpleModeController, "list_voices", return_value=[]), \
                patch("lindoma.core.audio_devices.list_output_devices", return_value=[]), \
                patch("lindoma.ui.plugin_settings.save_plugin_settings") as save:
            window = MainWindow(registry, settings_path=current().settings_file)
            window.show()
            try:
                window.settings_button.click()
                dialog = window._appearance_window
                self.assertTrue(dialog.isVisible())
                from PyQt6.QtCore import Qt
                from PyQt6.QtTest import QTest
                from PyQt6.QtWidgets import QComboBox
                button = next(b for b in dialog.nav_buttons if b.accessibleName() == tr("Голос и звук", "Voice and sound"))
                self.assertIsNone(dialog._plugins_page.content)
                dialog.resize(520, 390)
                app.processEvents()
                self.assertTrue(dialog.navigation.isVisible())
                self.assertTrue(button.isVisible())
                self.assertEqual(button.text(), "")
                self.assertFalse(button.icon().isNull())
                self.assertIsNone(dialog.findChild(QComboBox, "settings-section"))
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                app.processEvents()
                self.assertTrue(button.isChecked())
                self.assertEqual(dialog.category, "voice")
                dialog.navigate("voice", "effects")
                app.processEvents()
                panel = dialog.plugins
                self.assertTrue(dialog.active_scroll.widget().isAncestorOf(panel))
                self.assertIsInstance(panel, PluginSettingsPanel)
                self.assertIs(panel, dialog.plugins)
                self.assertTrue(panel.isVisible())
                self.assertFalse(panel.enabled.isChecked())
                save.assert_not_called()
            finally:
                window.close()
                app.processEvents()

    def test_no_implicit_save_and_separate_live_consent(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui import plugin_settings as panel
        app = QApplication.instance() or QApplication([])
        with patch.object(panel, "read_plugin_settings", return_value=panel.AudioPluginSettings()), \
                patch.object(panel, "save_plugin_settings") as save:
            widget = panel.PluginSettingsPanel()
            self.assertFalse(widget.live.isEnabled())
            self.assertEqual(widget.host.count(), 2)
            self.assertTrue(widget.editor.isHidden())
            widget.details.click()
            self.assertFalse(widget.editor.isHidden())
            widget.enabled.setChecked(True)
            widget.apply.click()
            save.assert_not_called()
            widget.model.setText("voice1")
            widget.apply.click()
            cfg = save.call_args.args[0]
            self.assertTrue(cfg.enabled)
            self.assertFalse(cfg.live_enabled)
            self.assertFalse(cfg.fallback_original)
            self.assertEqual(cfg.model_id, "voice1")
            widget.disable.click()
            disabled_cfg = save.call_args.args[0]
            self.assertFalse(disabled_cfg.enabled)
            self.assertEqual(disabled_cfg.model_id, "voice1")
            widget.close()
            app.processEvents()
