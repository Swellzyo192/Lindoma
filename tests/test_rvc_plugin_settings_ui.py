"""Regression tests for the explicit local conversion UI; never starts the service."""

import ast
import unittest
from pathlib import Path
from unittest.mock import patch


class SettingsEntry(unittest.TestCase):
    def test_settings_tab_is_reachable(self):
        ui = Path(__file__).resolve().parents[1] / "src/lindoma/ui"
        appearance = (ui / "appearance.py").read_text(encoding="utf-8")
        self.assertIn('tabs.addTab(self.plugins, tr("Плагины", "Plugins"))', appearance)
        self.assertIn(
            "self.settings_button.clicked.connect(self._open_settings)",
            (ui / "main_window.py").read_text(encoding="utf-8"),
        )
        ast.parse((ui / "plugin_settings.py").read_text(encoding="utf-8"))

    def test_no_implicit_save_and_separate_live_consent(self):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui import plugin_settings as panel

        app = QApplication.instance() or QApplication([])
        with (
            patch.object(panel, "read_plugin_settings", return_value=panel.AudioPluginSettings()),
            patch.object(panel, "save_plugin_settings") as save,
        ):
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
