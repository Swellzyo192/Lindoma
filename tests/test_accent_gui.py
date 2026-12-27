"""Accent settings are opt-in, engine-specific and reachable from Settings."""
from unittest import TestCase
from unittest.mock import Mock, patch
import os


class AccentGui(TestCase):
    def test_cis_catalog_entry_points(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.main_window import MainWindow
        from lindoma.ui.accent_settings import AccentSettings
        from lindoma.ui.voice_catalog import CatalogVoice, VoiceCatalogWindow
        from lindoma.core.runtime import SimpleModeController
        from lindoma.ui.i18n import tr
        from lindoma.user_paths import current
        app = QApplication.instance() or QApplication([])
        entries = [
            CatalogVoice("silero_cis_ru_aigul", "Aigul", "silero", "ru", "female", "high"),
            CatalogVoice("ru_RU-irina-medium", "Irina", "piper", "ru", "female", "high"),
        ]
        registry = Mock(languages=[], available_sources=[])
        registry.filter_voices.return_value = []
        with patch.object(SimpleModeController, "list_voices", return_value=[]), \
                patch("lindoma.core.audio_devices.list_output_devices", return_value=[]), \
                patch("lindoma.ui.accent_settings.config.get_mode", return_value="auto"), \
                patch("lindoma.ui.accent_settings.config.get_dictionary", return_value={}), \
                patch("lindoma.ui.main_window.VoiceCatalogWindow",
                      side_effect=lambda parent: VoiceCatalogWindow(parent=parent, entries=entries)), \
                patch("lindoma.ui.accent_settings.config.set_mode") as save:
            window = MainWindow(registry, settings_path=current().settings_file)
            window.show()
            try:
                window.settings_button.click()
                dialog = window._appearance_window
                from PyQt6.QtCore import Qt
                from PyQt6.QtTest import QTest
                from PyQt6.QtWidgets import QComboBox
                button = next(b for b in dialog.nav_buttons if b.accessibleName() == tr("Голос и звук", "Voice and sound"))
                self.assertIsNone(dialog._accents_page.content)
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
                dialog.navigate("voice", "pronunciation")
                app.processEvents()
                pane = dialog.accents
                self.assertTrue(dialog.active_scroll.widget().isAncestorOf(pane))
                self.assertIsInstance(pane, AccentSettings)
                self.assertEqual(pane._effective(), "silero_stress")
                self.assertTrue(pane.install.isEnabled())
                pane.install.click()
                app.processEvents()
                self.assertIs(window.tabs.currentWidget(), window.catalog_page)
                catalog = window._catalog_window
                self.assertEqual(catalog._origin_combo.currentData(), "curated:cis")
                self.assertEqual(catalog.card_count(), 1)
                self.assertEqual(catalog.cards()[0].voice.id, "silero_cis_ru_aigul")
                save.assert_not_called()
            finally:
                window.close()
                app.processEvents()

    def test_no_implicit_install_and_correct_modes(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.accent_settings import AccentSettings, parse_dictionary
        app = QApplication.instance() or QApplication([])
        with patch("lindoma.ui.accent_settings.config.get_mode", side_effect=lambda p: "auto" if p == "silero_cis" else "espeak"), \
                patch("lindoma.ui.accent_settings.config.get_dictionary", return_value={}), \
                patch("lindoma.ui.accent_settings.config.set_mode") as save:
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
