"""Desktop language selection, no network or synthesis."""

import unittest
from unittest.mock import Mock, patch

try:
    from PyQt6.QtWidgets import QApplication, QCheckBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "Qt required")
class LanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.pairs = [
            ("de-DE-KatjaNeural", "de"),
            ("ru-RU-Test", "ru"),
            ("en-US-AvaMultilingualNeural", "en"),
            ("en-US-Test", "en"),
            ("ar-SA-Test", "ar"),
        ]

    def test_popup_order_multi_reset_and_refresh(self):
        from lindoma.ui.language_filter import LanguageFilter

        f = LanguageFilter()
        self.addCleanup(f.close)
        f.set_options(["ru-RU", "de", "EN", "ar", "en_US"], True)
        self.assertEqual(f.keys, ["en", "ru", "universal", "ar", "de"])
        f.show()
        f.showPopup()
        self.app.processEvents()
        boxes = f._menu.findChildren(QCheckBox)
        boxes[0].click()
        boxes[1].click()
        self.assertTrue(f._menu.isVisible())
        self.assertEqual(f.currentText(), "ENG, RU")
        f._menu.close()
        f.set_options(["en", "ru", "ja"])
        self.assertEqual(f.selected, {"en", "ru"})
        f.showPopup()
        self.app.processEvents()
        f._menu.findChildren(QPushButton)[0].click()
        self.assertFalse(f.selected)
        f._menu.close()

    def test_catalog(self):
        from lindoma.ui.voice_catalog import CatalogVoice, VoiceCatalogWindow

        w = VoiceCatalogWindow(
            entries=[CatalogVoice(k, k, "edge", lang, "female", "high") for k, lang in self.pairs]
        )
        self.addCleanup(w.close)
        f = w._language_combo
        f._set(["en", "ru"])
        self.assertEqual(w.card_count(), 3)
        f._set(["universal"])
        self.assertEqual(w.card_count(), 1)
        f._set(["en", "universal"])
        self.assertEqual(w.card_count(), 2)
        w._reset_filters()
        self.assertEqual(w.card_count(), 5)

    def test_library(self):
        from lindoma.ui.voice_picker import VoicePicker
        from lindoma.voices.model import Voice, VoiceQuality, VoiceSource

        voices = [
            Voice(k, k, VoiceSource.EDGE, lang, lang, VoiceQuality.HIGH) for k, lang in self.pairs
        ]
        reg = Mock(languages=[], available_sources=[])
        reg.filter_voices.return_value = []
        reg.is_favorite.return_value = False
        picker = VoicePicker(reg)
        self.addCleanup(picker.close)
        picker._finish_scan(voices)
        picker.lang_combo._set(["ru", "en"])
        self.assertEqual(picker._list_widget.count(), 3)
        picker._finish_scan(voices[::-1])
        self.assertEqual(picker.lang_combo.selected, {"ru", "en"})
        picker.lang_combo._set(["universal"])
        self.assertEqual(picker._list_widget.count(), 1)

    def test_stream(self):
        from lindoma.core.runtime import SimpleModeController, VoiceOption
        from lindoma.ui.simple_mode import SimpleModeWindow

        options = [VoiceOption(k, k, "edge", language=lang) for k, lang in self.pairs]
        with patch.object(SimpleModeController, "list_voices", return_value=options):
            w = SimpleModeWindow()
            self.addCleanup(w.close)
            w.lang_filter._set(["en", "ru"])

            def visible():
                return sum(
                    not w._voice_list.item(i).isHidden() for i in range(w._voice_list.count())
                )

            self.assertEqual(visible(), 3)
            w.lang_filter._set(["universal"])
            self.assertEqual(visible(), 1)
            w._reset()
            self.assertEqual(visible(), 5)

    def test_search_never_shows_as_a_standalone_window(self):
        from PyQt6.QtCore import QEvent, QObject
        from PyQt6.QtWidgets import QLineEdit, QMenu, QWidget

        from lindoma.ui.language_filter import LanguageFilter

        class WindowProbe(QObject):
            def __init__(self):
                super().__init__()
                self.unexpected = []

            def eventFilter(self, obj, event):
                if (
                    event.type() == QEvent.Type.Show
                    and isinstance(obj, QWidget)
                    and obj.isWindow()
                    and not isinstance(obj, QMenu)
                ):
                    self.unexpected.append(type(obj).__name__)
                return False

        f = LanguageFilter()
        self.addCleanup(f.close)
        f.show()
        self.app.processEvents()
        probe = WindowProbe()
        self.app.installEventFilter(probe)
        try:
            for n in (10, 11, 76):
                f.set_options(["x" + str(i) for i in range(n)])
                f.showPopup()
                self.app.processEvents()
                search = f._menu.findChild(QLineEdit)
                self.assertEqual(search.isVisible(), n > 10)
                self.assertFalse(search.isWindow())
                self.assertTrue(f._menu.isVisible())
                f._menu.close()
                self.app.processEvents()
        finally:
            self.app.removeEventFilter(probe)
        self.assertEqual(probe.unexpected, [])
