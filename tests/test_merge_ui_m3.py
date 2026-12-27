"""0.5.3 M3 regressions: real Qt6, synthetic data, no network/audio."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lindoma.core.session_settings import load_session, save_session


class SessionPreferences(unittest.TestCase):
    def test_roundtrip_canonical_identifiers_and_other_preferences(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text('{"privacy":{"offline":true},"appearance":{"mode":"light"}}')
            save_session(path, platform="youtube", channel="https://twitch.tv/testroom?private=value",
                         video_id="https://youtu.be/abcdef01234?private=value",
                         voice_id="silero_ru_baya", output_device="USB", master_volume=23)
            save_session(path, master_volume=45)
            result = load_session(path)
            self.assertEqual((result.channel, result.video_id, result.voice_id, result.master_volume, result.output_device),
                             ("testroom", "abcdef01234", "silero_ru_baya", 45, "USB"))
            self.assertNotIn("private=value", path.read_text())
            self.assertTrue(json.loads(path.read_text())["privacy"]["offline"])
            previous = path.read_bytes()
            with self.assertRaises(ValueError):
                save_session(path, video_id="https://example.invalid/abc")
            self.assertEqual(path.read_bytes(), previous)

    def test_bad_values_and_invalid_json_fail_safe(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text('{"session":{"platform":false,"master_volume":101,"voice_id":3,"video_id":"bad"}}')
            loaded = load_session(path)
            self.assertEqual((loaded.platform, loaded.master_volume, loaded.video_id, loaded.voice_id),
                             ("twitch", 80, "", ""))
            path.write_text("{")
            from lindoma.core.settings_store import SettingsFormatError
            with self.assertRaises(SettingsFormatError):
                save_session(path, master_volume=20)
            self.assertEqual(path.read_text(), "{")


try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "Qt6 required")
class DesktopMerge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_deferred_pages_settings_and_missing_saved_voice(self):
        from lindoma.ui.main_window import MainWindow
        from lindoma.core.runtime import VoiceOption, SimpleModeController
        registry = Mock()
        registry.filter_voices.return_value = []
        registry.get_all_voices.return_value = []
        voices = [VoiceOption("ru_RU-irina-medium", "Irina (Piper, RU, local)", "piper"),
                  VoiceOption("en-US-AriaNeural", "Aria (Edge, EN, cloud)", "edge")]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_session(path, platform="youtube", channel="testroom", video_id="abcdef01234",
                         voice_id="silero_missing", master_volume=37)
            with patch.object(SimpleModeController, "list_voices", return_value=voices), \
                 patch.object(SimpleModeController, "start") as start, \
                 patch.object(SimpleModeController, "warm_voice"), \
                 patch("lindoma.core.audio_devices.list_output_devices", return_value=[]):
                w = MainWindow(registry, settings_path=path)
                w.show()
                try:
                    for _ in range(100):
                        self.app.processEvents()
                        if w._simple_window._voice_list.count():
                            break
                        time.sleep(.005)
                    self.assertIsNone(w._manual_chat)
                    self.assertIsNone(w._voice_picker)
                    self.assertIsNone(w._spoken_history)
                    self.assertEqual(w.tabs.count(), 5)
                    s = w._simple_window
                    self.assertEqual(s._platform_combo.currentData(), "youtube")
                    self.assertEqual(s._video_id_edit.text(), "abcdef01234")
                    self.assertEqual(s._channel_edit.text(), "testroom")
                    self.assertEqual(w.queue_panel.volume_slider.value(), 37)
                    self.assertEqual(s._voice_list.count(), 2)
                    self.assertEqual(s._voice_list.currentRow(), -1)
                    self.assertFalse(s._start_button.isEnabled())
                    w._open_settings()
                    d = w._appearance_window
                    self.assertEqual(d.stack.count(), 5)
                    for lazy in (d._filters_page, d._performance_page, d._plugins_page,
                                 d._accents_page, d._diagnostics_page, d._mentions_page, d._authors_page):
                        self.assertIsNone(lazy.content)
                    d.navigate("chat", "filters")
                    self.assertIsNotNone(d._filters_page.content)
                    self.assertIsNone(d._accents_page.content)
                    self.assertIsNone(d._performance_page.content)
                    self.assertIsNone(d._diagnostics_page.content)
                    self.assertIsNone(w._manual_chat)
                    d.filters.test_limit.setValue(3)
                    d.filters.save.click()
                    d.hide()
                    w.tabs.setCurrentIndex(1)
                    chat = w.manual_chat
                    self.assertIs(w.tabs.currentWidget(), chat)
                    chat.input.setText("😀аб")
                    self.assertEqual(chat._text_limit, 3)
                    chat.set_text_limit(2)
                    self.assertEqual(chat.input.text(), "😀аб")
                    self.assertFalse(chat.send.isEnabled())
                    chat.volume.setValue(.01)
                    self.assertEqual(chat.volume_slider.value(), 1)
                    w.tabs.setCurrentIndex(4)
                    self.assertIsNotNone(w._spoken_history)
                    self.assertIsNone(w._voice_picker)
                    start.assert_not_called()
                    registry.start_edge_refresh.assert_not_called()
                finally:
                    w.close()
                    self.app.processEvents()
            self.assertEqual(load_session(path).voice_id, "silero_missing")

    def test_incremental_cards_and_keyed_skip(self):
        from lindoma.ui.queue_panel import QueuePanel
        def m(key):
            return SimpleNamespace(message_id=key, user="viewer", message="literal sample",
                                   platform="twitch", is_subscriber=False, is_vip=False, is_mod=False)
        c = SimpleNamespace(running=True, paused=False, volume=.8,
                            pending_messages=[m("a"), m("b"), m("c")], active_message_id="a",
                            drop_counts={"stale": 2})
        c.inflight_message = c.pending_messages[0]
        c.skip_current = Mock(side_effect=lambda key: key == c.active_message_id)
        panel = QueuePanel(None, c)
        panel.show()
        self.app.processEvents()
        try:
            previous_b = panel._queue_list.itemWidget(panel._queue_list.item(1))
            self.assertTrue(panel.skip_btn.isEnabled())
            QTest.mousePress(panel.skip_btn, Qt.MouseButton.LeftButton)
            c.pending_messages = c.pending_messages[1:] + [m("d")]
            c.inflight_message = c.pending_messages[0]
            c.active_message_id = "b"
            panel.sync_playback_state("", "playing")
            self.assertIs(panel._queue_list.itemWidget(panel._queue_list.item(0)), previous_b)
            QTest.mouseRelease(panel.skip_btn, Qt.MouseButton.LeftButton)
            c.skip_current.assert_called_once_with("a")
            self.assertTrue(panel.drops.isVisible())
            self.assertEqual(panel._queue_list.count(), 3)
        finally:
            panel.close()

    def test_rvc_discovery_never_applies_stale_endpoint(self):
        from lindoma.ui import rvc_voice_library as module
        settings = SimpleNamespace(enabled=True, host="127.0.0.1", port=8000, model_id="old")
        with patch.object(module, "read_plugin_settings", return_value=settings), \
             patch.object(module, "list_profiles", return_value=[]), \
             patch.object(module, "save_profile") as save:
            w = module.RvcVoiceLibrary()
            w.refresh()
            old = w._generation
            settings.port = 9000
            w.refresh()
            model = SimpleNamespace(name="Synthetic", model_id="voice")
            w._receive_models(old, ("127.0.0.1",8000), [model])
            self.assertEqual(w.discovered.count(), 0)
            w._receive_models(w._generation, ("127.0.0.1",9000), [model])
            self.assertEqual(w.discovered.count(), 1)
            w.discovered.setCurrentRow(0)
            w.fill_discovered.click()
            self.assertEqual(w.model.text(), "voice")
            save.assert_not_called()
            settings.port = 8001
            w._fill_found()
            self.assertEqual(w.model.text(), "")
            self.assertEqual(w.discovered.count(), 0)
            w.close()


if __name__ == "__main__":
    unittest.main()
