"""Offline regression tests for the unified stream workspace."""

import asyncio
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lindoma.core.runtime import SimpleModeController, VoiceOption


class VoiceChanges(unittest.IsolatedAsyncioTestCase):
    async def test_next_message_changes_voice_without_dropping_queue(self):
        events, calls = [], []
        ctrl = SimpleModeController(
            engines={"silero": Mock(), "piper": Mock()},
            on_status=lambda text, kind: events.append(kind),
        )
        ctrl._log = Mock()
        ctrl._thread = threading.current_thread()
        ctrl._engine_name = "silero"
        ctrl._voice_id = "silero_ru_aidar"
        q = asyncio.Queue()
        for mid in ("one", "two", "three"):
            ctrl._pending[mid] = SimpleNamespace(message_id=mid)
            q.put_nowait(("user", mid, mid, time.perf_counter()))
        q.put_nowait(None)

        def synth(text, vid):
            calls.append((text, vid))
            if text == "one":
                ctrl.request_voice("silero_ru_baya")
            if text == "two":
                ctrl.request_voice("ru_RU-irina-medium")
            return b"wav", False

        ctrl._synthesize = synth
        ctrl._play_current = Mock()
        with patch("lindoma.core.runtime.is_voice_installed", return_value=True):
            count = await ctrl._worker(q, ctrl._voice_id, asyncio.Event())
        self.assertEqual(count, 3)
        self.assertEqual(
            calls,
            [
                ("one", "silero_ru_aidar"),
                ("two", "silero_ru_baya"),
                ("three", "ru_RU-irina-medium"),
            ],
        )
        self.assertEqual(events.count("voice_applied"), 2)
        self.assertEqual(ctrl.pending_messages, [])

    async def test_failed_preparation_retains_previous_voice(self):
        engine = Mock()
        engine.ensure_voice.side_effect = RuntimeError("test")
        ctrl = SimpleModeController(engines={"silero": engine})
        ctrl._thread = threading.current_thread()
        old = ctrl._voice_id
        self.assertTrue(ctrl.request_voice("silero_ru_aidar"))
        ctrl._apply_voice_change()
        self.assertEqual(ctrl._voice_id, old)
        self.assertTrue(ctrl.request_voice("ru-RU-SvetlanaNeural"))
        ctrl._apply_voice_change()
        self.assertEqual(ctrl._voice_id, old)


try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "Qt required")
class Workspace(unittest.TestCase):
    def setUp(self):
        from lindoma.ui.main_window import MainWindow

        self.app = QApplication.instance() or QApplication([])
        registry = Mock(languages=[], available_sources=[])
        registry.filter_voices.return_value = []
        self.voices = [
            VoiceOption("silero_ru_aidar", "Айдар (Silero, локально)", "silero"),
            VoiceOption("silero_ru_baya", "Байя (Silero, локально)", "silero"),
            VoiceOption("en-US-AriaNeural", "Aria (Edge, EN, облако)", "edge"),
        ]
        self.enterContext(
            patch.object(SimpleModeController, "list_voices", return_value=self.voices)
        )
        self.w = MainWindow(registry)
        self.addCleanup(self.w.close)
        self.w.resize(1010, 775)
        self.w.show()
        self.s = self.w._simple_window
        for _ in range(100):
            self.app.processEvents()
            if self.s._voice_list.count():
                break
            time.sleep(0.005)
        self.assertFalse(self.s.isWindow())
        self.assertEqual(self.s._voice_list.count(), 3)

    def test_search_filter_and_reset_preserve_target(self):
        s = self.s
        s._channel_edit.setText("test_room")
        s.search.setText("бай")
        s._first_match()
        self.assertEqual(s._selected_voice_id(), "silero_ru_baya")
        s.lang_filter.setCurrentIndex(s.lang_filter.findData("EN"))
        self.assertTrue(s._voice_list.isHidden())
        s.reset.click()
        self.assertEqual(s._selected_voice_id(), "silero_ru_baya")
        self.assertEqual(s._channel_edit.text(), "test_room")
        s._platform_combo.setCurrentIndex(1)
        self.assertTrue(s._video_id_edit.isVisible())
        self.assertFalse(s._channel_edit.isVisible())
        s._platform_combo.setCurrentIndex(0)
        self.assertEqual(s._channel_edit.text(), "test_room")

    def test_catalog_returns_to_stream(self):
        from lindoma.ui.voice_catalog import VoiceCatalogWindow

        with patch(
            "lindoma.ui.main_window.VoiceCatalogWindow",
            side_effect=lambda parent: VoiceCatalogWindow(parent=parent, entries=[]),
        ):
            self.s.catalog.click()
            self.assertFalse(self.w._catalog_window.isWindow())
            self.w._catalog_window.voice_selected.emit("silero_ru_baya")
            self.assertIs(self.w.tabs.currentWidget(), self.w.workspace)
            self.assertEqual(self.s._selected_voice_id(), "silero_ru_baya")

    def test_account_and_small_layout(self):
        s = self.s
        for size in [(480, 460), (800, 600), (1010, 775)]:
            self.w.resize(*size)
            self.app.processEvents()
            self.assertTrue(s._start_button.isVisible())
            self.assertEqual(s._setup_scroll.horizontalScrollBar().maximum(), 0)
        with patch.object(s, "_launch_twitch_operation") as launch:
            s._account_link.click()
            d = self.w._appearance_window
            self.assertIs(d.tabs.currentWidget(), d.connections)
            self.assertTrue(d.connections.isAncestorOf(s.account_tools))
            launch.assert_not_called()
