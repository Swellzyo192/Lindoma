import json
import os
import tempfile
import unittest
from pathlib import Path

from lindoma.core.message_filters import FilterSettings, load_filter_settings, save_filter_settings

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ChatFilterSettingsTest(unittest.TestCase):
    def test_partial_invalid_and_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(
                json.dumps(
                    {
                        "other": 12,
                        "filters": {
                            "unknown": True,
                            "cooldown_seconds": 0,
                            "max_message_age_s": "Infinity",
                            "swear_words": [12, "word", "x" * 65],
                        },
                    }
                )
            )
            loaded = load_filter_settings(path)
            self.assertEqual(
                (loaded.cooldown_seconds, loaded.max_message_age_s, loaded.swear_words),
                (0, 20, ["word"]),
            )
            save_filter_settings(loaded, path)
            out = json.loads(path.read_text())
            self.assertEqual(out["other"], 12)
            self.assertTrue(out["filters"]["unknown"])

    def test_actual_save_control(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            panel = ChatFilterSettingsPanel(settings_path=path)
            panel.cooldown.setValue(0)
            panel.words.setPlainText("x" * 65)
            panel.save.click()
            self.assertFalse(path.exists())
            panel.words.setPlainText("one\ntwo")
            panel.save.click()
            self.assertEqual(
                load_filter_settings(path),
                FilterSettings(cooldown_seconds=0, swear_words=["one", "two"]),
            )

    def test_platform_buttons_preserve_manual_list(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            panel = ChatFilterSettingsPanel(settings_path=path)
            self.assertFalse(any(c.isChecked() for c in panel.preset_checks.values()))
            panel.words.setPlainText("sample phrase")
            panel.platform_buttons["twitch"].click()
            self.assertFalse(path.exists())
            self.assertTrue(
                all(
                    c.isChecked() == k.startswith("twitch_") for k, c in panel.preset_checks.items()
                )
            )
            panel.platform_buttons["youtube"].click()
            panel.platform_buttons["twitch"].click()
            panel.save.click()
            actual = load_filter_settings(path)
            self.assertEqual(set(actual.preset_ids), {"youtube_profanity", "youtube_insults"})
            self.assertEqual(actual.swear_words, ["sample phrase"])
            restored = ChatFilterSettingsPanel(settings_path=path)
            self.assertEqual(restored.words.toPlainText(), "sample phrase")
            self.assertTrue(restored.preset_checks["youtube_insults"].isChecked())
            panel.close()
            restored.close()
            app.processEvents()

    def test_phrase_editor_mode_persistence_and_rejection(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            panel = ChatFilterSettingsPanel(settings_path=path)
            self.assertFalse(panel.replacement.isEnabled())
            self.assertEqual(panel.replacement.text(), "***")
            panel.swears.setCurrentIndex(panel.swears.findData("replace"))
            self.assertTrue(panel.replacement.isEnabled())
            panel.words.setPlainText("sample")
            for bad in ["", " " * 5, "a" * 81, "the SAMPLE phrase"]:
                panel.replacement.setText(bad)
                panel.save.click()
                self.assertFalse(path.exists())
            panel.replacement.setText("слово скрыто фильтром")
            panel.save.click()
            self.assertEqual(load_filter_settings(path).swear_replacement, "слово скрыто фильтром")
            self.assertEqual(load_filter_settings(path).swear_words, ["sample"])
            panel.swears.setCurrentIndex(panel.swears.findData("skip"))
            self.assertFalse(panel.replacement.isEnabled())
            self.assertEqual(panel.replacement.text(), "слово скрыто фильтром")
            panel.close()
            app.processEvents()
