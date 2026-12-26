"""Desktop catalog regressions. Use synthetic entries, no model/network playback."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "requires Qt")
class CatalogGuiAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_group_lookup_filters_long_names_and_deferred_completion(self):
        from PyQt6.QtCore import QTimer

        from lindoma.ui import i18n
        from lindoma.ui import voice_catalog as vc

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for language in ("ru", "en"):
                with (
                    self.subTest(language=language),
                    patch.object(i18n, "_active", language),
                    patch.object(vc.voice_downloader, "ensure_voice_index_copy"),
                ):
                    names = ("aidar", "baya", "kseniya", "xenia", "eugene")
                    rows = [
                        vc.CatalogVoice("silero_ru_" + n, n, "silero", "ru", "female", "high")
                        for n in names
                    ]
                    rows += [
                        vc.CatalogVoice(
                            "kokoro_ru_masha", "Masha", "kokoro", "ru", "female", "high"
                        )
                    ]
                    rows += [
                        vc.CatalogVoice(f"x-{n}", "x" * 180, "edge", "en", "female", "high")
                        for n in range(22)
                    ]
                    w = vc.VoiceCatalogWindow(
                        entries=rows, cache_dir=directory, previews_dir=directory
                    )
                    try:
                        w.show()
                        w.resize(500, 520)
                        self.app.processEvents()
                        self.assertEqual(w._scroll.horizontalScrollBar().maximum(), 0)
                        w._search.setText("silero 5.6")
                        self.assertEqual(len(w._cards), 1)
                        card = w._cards[0]
                        self.assertEqual(len(card.members), 5)
                        card.toggle.click()
                        card.selector.setCurrentIndex(1)
                        self.assertTrue(card._select_btn.isHidden())
                        QTimer.singleShot(0, lambda: card._on_downloaded(notify=False))
                        self.app.processEvents()
                        selected = []
                        w.voice_selected.connect(selected.append)
                        card._select_btn.click()
                        self.assertEqual(selected, ["silero_ru_baya"])
                        w._search.setText("Маша")
                        self.assertEqual([x.voice.id for x in w._cards], ["kokoro_ru_masha"])
                        w._search.setText("absent-item")
                        self.assertFalse(w._cards)
                        w._reset.click()
                        w._next.click()
                        self.assertEqual(w._page, 1)
                    finally:
                        w.close()

    def test_engine_failure_is_handled_off_widget_thread(self):
        from types import SimpleNamespace

        from lindoma.ui.voice_picker import VoicePicker

        voice = SimpleNamespace(
            name="TEST",
            id="sample",
            language="ru",
            language_name="RU",
            quality=SimpleNamespace(value="high"),
            source=SimpleNamespace(value="piper"),
            is_local=True,
            tags=[],
        )
        callers = []

        class Registry:
            languages = ["ru"]
            available_sources = [voice.source]

            def filter_voices(self, filters):
                return [voice]

            def is_favorite(self, vid):
                return False

            def get_voice_by_id(self, vid):
                return voice

            @property
            def engines(self):
                callers.append(threading.get_ident())
                raise ImportError("synthetic missing integration")

        w = VoicePicker(Registry())
        try:
            w._list_widget.setCurrentRow(0)
            w._play_preview()
            for _ in range(100):
                self.app.processEvents()
                if not w._preview_busy:
                    break
                time.sleep(0.005)
            self.assertFalse(w._preview_busy)
            self.assertTrue(callers)
            self.assertNotIn(threading.get_ident(), callers)
            self.assertTrue(w.preview_btn.isEnabled())
        finally:
            w.close()
