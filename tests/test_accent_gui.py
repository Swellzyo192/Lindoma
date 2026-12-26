"""Accent settings are opt-in, engine-specific and reachable from Settings."""

import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


class AccentGui(TestCase):
    def test_cis_catalog_entry_points(self):
        ui = Path(__file__).resolve().parents[1] / "src/lindoma/ui"
        self.assertIn(
            "tabs.addTab(self.accents", (ui / "appearance.py").read_text(encoding="utf-8")
        )
        self.assertIn(
            "self._catalog_window.show_cis_pack()",
            (ui / "main_window.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            'self._origin_combo.findData("curated:cis")',
            (ui / "voice_catalog.py").read_text(encoding="utf-8"),
        )

    def test_no_implicit_install_and_correct_modes(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.accent_settings import AccentSettings, parse_dictionary

        app = QApplication.instance() or QApplication([])
        with (
            patch(
                "lindoma.ui.accent_settings.config.get_mode",
                side_effect=lambda p: "auto" if p == "silero_cis" else "espeak",
            ),
            patch("lindoma.ui.accent_settings.config.get_dictionary", return_value={}),
            patch("lindoma.ui.accent_settings.config.set_mode") as save,
        ):
            panel = AccentSettings()
            self.assertEqual(panel._effective(), "silero_stress")
            panel.profile.setCurrentIndex(1)
            self.assertEqual(panel._effective(), "espeak")
            self.assertEqual(panel.mode.findData("silero_stress"), -1)
            save.assert_not_called()
            self.assertEqual(parse_dictionary("замок=зам+ок"), {"замок": "зам+ок"})
            with self.assertRaises(ValueError):
                parse_dictionary("a=b\na=c")
            panel.close()
            app.processEvents()
