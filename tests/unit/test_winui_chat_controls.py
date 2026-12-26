"""Offscreen interaction tests; no account, downloads, devices or playback."""
from __future__ import annotations

import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication, QFrame, QScrollArea
except ImportError as exc:
    raise unittest.SkipTest("Qt 6 is not installed") from exc

from lindoma.core.runtime import CURATED_VOICES, SimpleModeController
from lindoma.ui.queue_panel import QueueCard, QueuePanel
from lindoma.ui.simple_mode import SimpleModeWindow, TwitchSetupDialog


def message(mid, text="Проверка"):
    return SimpleNamespace(message_id=mid, user="Стример", platform="twitch", message=text,
                           is_mod=True, is_subscriber=False, is_vip=False)


class ChatControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        for target, result in (("lindoma.core.audio_devices.list_output_devices", []),
                               ("lindoma.core.audio_devices.load_output_device", ""),
                               ("lindoma.core.audio_devices.save_output_device", None),
                               ("lindoma.core.env.resolve_twitch_env", SimpleNamespace(source="primary", token="test-token", client_id="test-app", env={}))):
            ctx = patch(target, return_value=result)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.ctrl = Mock(running=False)
        self.ctrl.list_voices.return_value = list(CURATED_VOICES)
        self.ctrl.voice_tuning.return_value = SimpleNamespace(volume=.3, speed=1.5)
        self.win = SimpleModeWindow(self.ctrl)
        self.addCleanup(self.win.close)
        self.win.show()
        self.app.processEvents()

    def test_platform_and_start_guard_exact_target(self):
        w = self.win
        self.assertFalse(w._channel_edit.text())
        self.assertFalse(w._start_button.isEnabled())
        w._channel_edit.setText("## ")
        self.assertFalse(w._start_button.isEnabled())
        w._channel_edit.setText("channel")
        self.assertTrue(w._start_button.isEnabled())
        w._platform_combo.setCurrentIndex(1)
        self.assertFalse(w._channel_edit.isVisible())
        self.assertFalse(w._twitch_button.isVisible())
        self.assertFalse(w._start_button.isEnabled())
        w._video_id_edit.setText("abcdefghijk")
        w._start_button.click()
        self.assertEqual(self.ctrl.start.call_args.args[0], "abcdefghijk")
        self.assertEqual(self.ctrl.start.call_args.kwargs["platform"], "youtube")
        self.assertFalse(w._platform_combo.isEnabled())
        self.assertFalse(w._calibrate_button.isEnabled())
        w._start_button.click()
        self.ctrl.stop.assert_called_once_with(timeout=0)
        self.assertTrue(w._video_id_edit.isEnabled())

    def test_volume_value_feedback_does_not_loop(self):
        w = self.win
        panel = QueuePanel(None)
        self.addCleanup(panel.close)
        seen = []
        w.master_volume_changed.connect(seen.append)
        w.master_volume_changed.connect(panel.reflect_master_volume)
        panel.volume_slider.valueChanged.connect(w.reflect_master_volume)
        w._volume_slider.setValue(39)
        self.assertEqual(panel.volume_slider.value(), 39)
        self.assertIn("39%", panel._volume_value.text())
        panel.volume_slider.setValue(0)
        self.assertEqual(w._volume_slider.value(), 0)
        self.assertIn("0%", w._master_caption.text())
        self.assertEqual(seen, [39])

    def test_refresh_preserves_selection_and_does_not_save_unrelated_tuning(self):
        w = self.win
        chosen = CURATED_VOICES[1].id
        w.select_voice(chosen)
        self.ctrl.list_voices.return_value = list(reversed(CURATED_VOICES))
        self.ctrl.set_voice_tuning.reset_mock()
        w.refresh_voices()
        self.assertEqual(w._selected_voice_id(), chosen)
        self.ctrl.set_voice_tuning.assert_not_called()
        self.assertIn("30%", w._voice_vol_caption.text())
        self.assertEqual(w._speed_caption.text(), "Скорость речи: 1,5×")
        w._voice_speed_slider.setValue(120)
        self.ctrl.set_voice_tuning.assert_called_once_with(chosen, .3, 1.2)

    def test_catalog_voice_deferred_while_streaming(self):
        # Legacy controllers cannot hot-switch. Modern ones have a separate Apply action.
        del self.ctrl.request_voice
        w = self.win
        w._channel_edit.setText("abc")
        w._start_button.click()
        previous = w._selected_voice_id()
        w.select_voice(CURATED_VOICES[1].id)
        self.assertEqual(w._selected_voice_id(), previous)
        w._start_button.click()
        self.assertEqual(w._selected_voice_id(), CURATED_VOICES[1].id)

    def test_setup_failure_or_done_clears_one_time_code(self):
        dialog = TwitchSetupDialog()
        self.addCleanup(dialog.close)
        for terminal in (dialog.mark_done, lambda: dialog.show_error("Остановлено")):
            dialog.show_code("TESTCODE", "https://www.twitch.tv/activate")
            self.assertTrue(dialog._browser_button.isEnabled())
            terminal()
            self.assertFalse(dialog._browser_button.isEnabled())
            self.assertFalse(dialog._code_label.text())
            self.assertEqual(dialog._dismiss_button.text(), "Закрыть")
        dialog.show()
        dialog._dismiss_button.click()
        self.assertFalse(dialog.isVisible())

    def _wait_until(self, predicate):
        end = time.monotonic() + 2.0
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()
        self.assertTrue(predicate())

    def test_calibration_background_busy_success_failure(self):
        w = self.win
        w._channel_edit.setText("test")
        release = threading.Event()
        def fake_calibrate():
            assert release.wait(1)
            return SimpleNamespace(recommended_engine="piper", reason="демо")
        with patch("lindoma.hardware.scanner.calibrate", side_effect=fake_calibrate):
            w._calibrate_button.click()
            self.assertFalse(w._calibrate_button.isEnabled())
            self.assertFalse(w._start_button.isEnabled())
            release.set()
            self._wait_until(w._calibrate_button.isEnabled)
        self.assertIn("демо", w._rec_label.text())
        with patch("lindoma.hardware.scanner.calibrate", side_effect=ValueError("test")):
            w._calibrate_button.click()
            self._wait_until(w._calibrate_button.isEnabled)
        self.assertTrue(w._start_button.isEnabled())
        self.assertIn("не удалась",w._status_label.text())
        self.assertIn("демо",w._rec_label.text())

    def test_device_persistence_failure_after_launch_remains_stoppable(self):
        w = self.win
        w._channel_edit.setText("test")
        w._device_combo.addItem("Кабель", "Кабель")
        w._device_combo.setCurrentIndex(1)
        from lindoma.user_paths import current
        path = current().settings_file
        path.parent.mkdir(parents=True, exist_ok=True)
        previous = b'{"output_device": "", "other": 1}'
        path.write_bytes(previous)
        path.chmod(0o400)
        try:
            w._start_button.click()
            self.assertEqual(self.ctrl.start.call_args.kwargs["device"], "Кабель")
            self.assertEqual(w._start_button.text(), "Стоп")
            self.assertFalse(w._device_combo.isEnabled())
            self.assertIn("не удалось сохранить", w._status_label.text().casefold())
            self.assertEqual(path.read_bytes(), previous)
            w._start_button.click()
            self.assertTrue(w._device_combo.isEnabled())
            self.ctrl.stop.assert_called_once_with(timeout=0)
        finally:
            path.chmod(0o600)

    def test_failed_start_recovers_without_claiming_running(self):
        w = self.win
        w._channel_edit.setText("test")
        self.ctrl.start.side_effect = ValueError("нет канала")
        w._start_button.click()
        self.assertFalse(w._running)
        self.assertEqual(w._start_button.text(),"Старт")
        self.assertIn("Не удалось запустить",w._status_label.text())
        self.assertTrue(w._platform_combo.isEnabled())

    def test_twitch_only_opens_valid_activation_and_clears_on_error(self):
        dlg = TwitchSetupDialog()
        self.addCleanup(dlg.close)
        with patch("lindoma.ui.simple_mode.QDesktopServices") as browser:
            dlg.show_code("TEST", "https://example.invalid/activate")
            dlg._browser_button.click()
            browser.openUrl.assert_not_called()
            dlg.show_code("TEST", "https://www.twitch.tv/activate")
            browser.openUrl.return_value=False
            dlg._browser_button.click()
            browser.openUrl.assert_called_once()
            self.assertIn("вручную",dlg._status_label.text())

    def test_scrolling_small_window_keeps_stop_action_visible(self):
        self.win.resize(400, 385)
        self.app.processEvents()
        scroll = self.win.findChild(QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(self.win._start_button.isVisibleTo(self.win.centralWidget()))
        self.assertFalse(scroll.isAncestorOf(self.win._start_button))

    def test_queue_buttons_follow_worker_state_and_skip_specific_id(self):
        a,b = message("a"),message("b")
        c = SimpleNamespace(running=False, paused=False, volume=.3, active_message_id=None,
                            inflight_message=None, pending_messages=[], pause=Mock(), resume=Mock(),
                            skip_current=Mock(return_value=True), clear=Mock(), set_volume=Mock())
        p = QueuePanel(None, c)
        self.addCleanup(p.close)
        self.assertFalse(any(x.isEnabled() for x in (p.pause_btn, p.clear_btn, p.skip_btn)))
        c.running=True; c.pending_messages=[a]; c.inflight_message=a
        p._sync_from_controller()
        self.assertTrue(p.pause_btn.isEnabled())
        self.assertFalse(p.skip_btn.isEnabled())
        self.assertIn("Синтез", p.status_label.text())
        c.pending_messages.append(b)
        p._sync_from_controller(); p.skip_btn.click()
        c.skip_current.assert_not_called()
        c.active_message_id = "a"
        p._sync_from_controller(); p.skip_btn.click()
        c.skip_current.assert_called_once_with("a")
        c.clear.side_effect=lambda: c.pending_messages.clear()
        p.clear_btn.click()
        c.clear.assert_called_once()
        self.assertEqual(p._messages,[a])
        self.assertIn("Прерываю", p.status_label.text())
        self.assertFalse(p.clear_btn.isEnabled())
        p.volume_slider.setValue(23)
        c.set_volume.assert_called_once_with(.23)

    def test_skip_target_does_not_consume_a_later_arrival(self):
        c = SimpleModeController()
        a,b = message("a"),message("b")
        c._pending["a"] = a
        self.assertTrue(c._claim_pending("a"))
        self.assertFalse(c.skip_waiting("a"))
        self.assertFalse(c.skip_waiting("not-present"))
        c._pending["b"] = b
        self.assertTrue(c.skip_waiting("b"))
        self.assertEqual(c.pending_messages,[a])
        self.assertFalse(c.skip_current("missing"))
        c._drop_pending("a")
        self.assertIsNone(c.inflight_message)

    def test_real_controller_pipeline_with_offline_listener_and_player(self):
        import asyncio
        opened, entered, release = threading.Event(), threading.Event(), threading.Event()
        heard = []
        class Listener:
            def set_event_listener(_, events):
                self.events = events
            async def connect(_, target):
                opened.set()
            async def disconnect(_):
                return
            async def wait_disconnected(_):
                await asyncio.Event().wait()
        engine = SimpleNamespace(speak=lambda text, voice, **kwargs: text.encode())
        def player(audio, *args, **kwargs):
            heard.append(audio.decode())
            entered.set()
            release.wait(2)
        ctrl = SimpleModeController(engines={"piper":engine}, listener_factory=Listener,
                                    player=player)
        ctrl.list_voices = lambda: list(CURATED_VOICES)
        w = SimpleModeWindow(ctrl)
        ctrl.on_status = w._bridge.status.emit
        q = QueuePanel(None, ctrl)
        self.addCleanup(w.close)
        self.addCleanup(q.close)
        def finish():
            release.set()
            ctrl.stop(timeout=2)
        self.addCleanup(finish)
        w._platform_combo.setCurrentIndex(1)
        w._video_id_edit.setText("offlineDemo")
        with patch("lindoma.core.runtime._default_engine", return_value=engine):
            w._start_button.click()
        self._wait_until(opened.is_set)
        self.events.on_message(message("1","первое"))
        self._wait_until(entered.is_set)
        for mid in ("2","3"):
            m = message(mid,"сообщение " + mid)
            m.user = "demo" + mid
            self.events.on_message(m)
        self._wait_until(lambda:len(ctrl.pending_messages)==3)
        q._sync_from_controller()
        q.pause_btn.click()
        self.assertTrue(ctrl.paused)
        q.skip_btn.click()
        # The injected legacy player finishes only after release; its item is
        # classified as interrupted, and both queued messages survive.
        release.set()
        self._wait_until(lambda:ctrl.active_message_id is None)
        self.assertEqual(len(ctrl.pending_messages),2)
        self.assertEqual(ctrl.played,0)
        q._sync_from_controller()
        self.assertFalse(q.skip_btn.isEnabled())
        q.clear_btn.click()
        self._wait_until(lambda:not ctrl.pending_messages)
        q._sync_from_controller(); q.pause_btn.click()
        self.assertFalse(ctrl.paused)
        m = message("4","четвёртое"); m.user="demo4"
        self.events.on_message(m)
        self._wait_until(lambda:ctrl.played==1)
        self.assertEqual(heard,["первое","четвёртое"])
        w._start_button.click()
        self._wait_until(lambda:not ctrl.running and w._start_button.isEnabled())

    def test_empty_state_fits_on_narrow_panel(self):
        p = QueuePanel(None)
        self.addCleanup(p.close)
        p.resize(320,360); p.show()
        self.app.processEvents()
        empty = p._empty_hint
        self.assertTrue(empty.isVisible())
        self.assertEqual(p._queue_list.count(), 0)
        self.assertGreaterEqual(empty.height(), empty.heightForWidth(empty.width()))

    def test_role_badge_restored_after_active_and_long_text_accessible(self):
        m = message("a", "Текст <b>не HTML</b> " * 20)
        card = QueueCard(m)
        self.addCleanup(card.close)
        self.assertEqual(card._status_icon.text(),"Модератор")
        card.set_current(True); self.assertEqual(card._status_icon.text(),"Озвучивается")
        card.set_current(False); self.assertEqual(card._status_icon.text(),"Модератор")
        self.assertIn(m.message, card.accessibleName())
        self.assertEqual(card._body.textFormat(), Qt.TextFormat.PlainText)
        self.assertNotIn("<b>", card._body.toolTip())
        self.assertGreaterEqual(card.row_height(240), card.row_height(720))
