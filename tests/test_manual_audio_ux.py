"""State regressions; no real audio, device probing, model downloads or credentials."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None

@unittest.skipUnless(QApplication, "Qt Widgets required")
class ManualAudioUx(unittest.TestCase):
    def setUp(self):
        from lindoma.ui.manual_chat import ManualChat, SILERO_VOICE_IDS
        self.app = QApplication.instance() or QApplication([])
        self.registry = Mock()
        self.chat = ManualChat(self.registry)
        self.ids = SILERO_VOICE_IDS[:2]
        self.enterContext(patch("lindoma.ui.manual_chat._metric"))
        self.voices = [SimpleNamespace(id=k, name=k, language="ru", source=s, is_local=s!="edge")
                       for k,s in [(self.ids[0],"silero"),(self.ids[1],"silero"),("cloud","edge"),("local","piper")]]
        self.chat._receive_scan(self.voices,["test-device"])
        self.addCleanup(self.chat.close)

    def spin(self, predicate):
        end=time.monotonic()+2
        while not predicate() and time.monotonic()<end:
            self.app.processEvents()
            time.sleep(.002)
        self.assertTrue(predicate())

    def test_history_action_and_length_message_follow_real_state(self):
        chat = self.chat
        self.assertFalse(chat.clear.isEnabled())
        chat.history.appendPlainText("test")
        self.assertTrue(chat.clear.isEnabled())
        chat.clear.click()
        self.assertFalse(chat.clear.isEnabled())
        chat.select_voice("local")
        chat.set_text_limit(3)
        chat.input.setText("1234")
        self.assertFalse(chat.send.isEnabled())
        self.assertIn("длиннее лимита", chat.status.text())
        chat.input.setText("123")
        self.assertTrue(chat.send.isEnabled())
        self.assertNotIn("длиннее лимита", chat.status.text())

    def test_speaker_switch_in_one_package_keeps_prepare_and_draft(self):
        entered,finish=threading.Event(),threading.Event()
        def prepare(vid, *, cancel_event):
            entered.set()
            return finish.wait(2) and not cancel_event.is_set()
        self.registry._get_engine.return_value.prepare.side_effect=prepare
        self.chat._active_tab=True
        self.chat._maybe_prepare()
        self.addCleanup(finish.set)
        self.spin(entered.is_set)
        self.chat.input.setText("draft")
        original=self.chat._warm
        self.chat.select_voice(self.ids[1])
        self.assertIs(original,self.chat._warm)
        self.assertFalse(original[1].is_set())
        finish.set()
        self.spin(lambda:self.chat._warm is None and self.chat.send.isEnabled())
        self.registry._get_engine.return_value.prepare.assert_called_once()
        self.assertEqual(self.chat.input.text(),"draft")
        self.registry._get_engine.return_value.speak.assert_not_called()
        self.chat.select_voice("cloud")
        self.assertFalse(self.chat.send.isEnabled())
        self.assertIn("Edge", self.chat.status.text())

    def test_gone_device_blocks_send_but_can_be_explicitly_changed(self):
        self.chat.select_voice("local")
        self.chat.input.setText("draft")
        self.chat.device.setCurrentIndex(1)
        self.chat._receive_scan(self.voices,[])
        self.assertEqual(self.chat.device.currentData(),"test-device")
        self.assertFalse(self.chat.send.isEnabled())
        self.chat.speak()
        self.registry._get_engine.assert_not_called()
        self.chat.device.setCurrentIndex(0)
        self.assertTrue(self.chat.send.isEnabled())
        self.assertEqual(self.chat.input.text(),"draft")

    def test_volume_keyboard_step_matches_numeric_precision(self):
        self.chat.volume.setValue(0)
        self.chat.volume_slider.triggerAction(self.chat.volume_slider.SliderAction.SliderSingleStepAdd)
        self.assertEqual(self.chat.volume.value(),.01)
        self.assertEqual(self.chat.volume_slider.value(),1)


    def test_offline_edge_does_not_send_even_with_consent(self):
        with patch("lindoma.core.privacy.offline_enabled", return_value=True):
            self.chat.select_voice("cloud")
            self.chat.input.setText("draft")
            self.chat.cloud_ok.setChecked(True)
            self.assertFalse(self.chat.send.isEnabled())
            self.assertIn("Edge", self.chat.status.text())
            self.chat.speak()
            self.registry._get_engine.assert_not_called()

    def test_inherited_missing_device_and_explicit_system_output(self):
        chat = self.chat
        chat.select_voice("local")
        chat.input.setText("draft")
        with patch.object(chat.output, "_device", "missing USB"):
            chat._sync()
            self.assertFalse(chat.send.isEnabled())
            chat.speak()
            self.registry._get_engine.assert_not_called()
            self.assertEqual(chat.input.text(), "draft")
            chat.device.setCurrentIndex(chat.device.count()-1)
            self.assertEqual(chat._effective_device(), "")
            self.assertTrue(chat.send.isEnabled())
            chat._receive_scan(self.voices, [])
            self.assertEqual(chat._effective_device(), "")

    def test_unplug_after_scan_prevents_synthesis(self):
        chat = self.chat
        chat.select_voice("local")
        chat.device.setCurrentIndex(1)
        chat.input.setText("draft")
        with patch("lindoma.core.audio_devices.list_output_devices", return_value=[]):
            chat.speak()
            self.spin(lambda: chat.job.cancel_event is None)
        self.registry._get_engine.assert_not_called()
        self.assertEqual(chat.input.text(), "draft")
        self.assertFalse(chat.send.isEnabled())
        self.assertFalse(chat.history.toPlainText())

    def test_failed_playback_and_retry_keep_next_draft(self):
        chat = self.chat
        chat.select_voice("local")
        chat.input.setText("draft")
        with patch("lindoma.ui.manual_chat.process_audio",return_value=b"wav"), patch.object(chat.output,"play") as play:
            play.side_effect = RuntimeError("private")
            chat.speak()
            self.spin(lambda:chat.job.cancel_event is None)
            self.assertEqual(chat.input.text(),"draft")
            self.assertFalse(chat.history.toPlainText())
            play.side_effect = None
            chat.speak()
            chat.input.setText("next")
            self.spin(lambda:chat.job.cancel_event is None)
            self.assertEqual(chat.input.text(),"next")
            self.assertTrue(chat.history.toPlainText().endswith("draft"))
            chat.speak()
            self.spin(lambda:chat.job.cancel_event is None)
            self.assertEqual(chat.input.text(),"")

    def test_switch_away_during_warmup_resets_status(self):
        chat = self.chat
        entered,finish=threading.Event(),threading.Event()
        self.addCleanup(finish.set)
        def prepare(*args, **kw):
            entered.set()
            return finish.wait(2)
        self.registry._get_engine.return_value.prepare.side_effect=prepare
        chat._active_tab=True
        chat._maybe_prepare()
        self.spin(entered.is_set)
        chat.input.setText("draft")
        chat.select_voice("local")
        pending=chat.status.text()
        finish.set()
        self.spin(lambda:chat._warm is None)
        self.assertNotEqual(chat.status.text(),pending)
        self.assertTrue(chat.send.isEnabled())
        self.assertFalse(chat.stop_button.isEnabled())

    def test_chat_card_separates_speech_and_terminal_failures(self):
        from lindoma.ui.main_window import MainWindow
        from PyQt6.QtWidgets import QLabel
        w=SimpleNamespace(connections=SimpleNamespace(chat=QLabel()),_appearance_window=None,
                          status_bar=Mock(),set_status=Mock())
        emit=lambda kind,text="private": MainWindow._session_status(w,text,kind)
        emit("connected")
        connected=w.connections.chat.text()
        for kind in ("error","playing","idle"):
            emit(kind)
            self.assertEqual(w.connections.chat.text(),connected)
            self.assertNotIn("private",w.connections.chat.text())
        emit("stopped")
        emit("terminal_error","Twitch 403")
        self.assertIn("403",w.connections.chat.text())
        emit("connecting")
        self.assertNotIn("403",w.connections.chat.text())
