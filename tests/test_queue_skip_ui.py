"""Desktop Skip: only the displayed playing utterance can be interrupted."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = None


def message(mid):
    return SimpleNamespace(message_id=mid, user="viewer", message="same text",
                           platform="twitch", is_subscriber=False, is_vip=False, is_mod=False)


class Playback:
    running = True
    paused = False
    volume = .0001

    def __init__(self):
        self.items = [message("a"), message("b")]
        self.pending_messages = list(self.items)
        self.active_message_id = None
        self.inflight_message = self.items[0]
        self.requests = []
        self.accepted = []

    def skip_current(self, target):
        self.requests.append(target)
        if target != self.active_message_id or target in self.accepted:
            return False
        self.accepted.append(target)
        return True

    def skip_waiting(self, *_):
        raise AssertionError("Desktop Skip targeted a queued utterance")


@unittest.skipUnless(QApplication, "Qt Widgets required")
class QueueSkipUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from lindoma.ui.queue_panel import QueuePanel
        self.ctrl = Playback()
        self.panel = QueuePanel(None, self.ctrl)
        self.panel.show()
        self.app.processEvents()
        self.addCleanup(self.panel.close)

    def test_synthesis_and_waiting_cannot_arm_a_future_skip(self):
        p, c = self.panel, self.ctrl
        for inflight in [c.items[0], None]:
            c.inflight_message = inflight
            p._sync_from_controller()
            self.assertFalse(p.skip_btn.isEnabled())
            p.skip_btn.click()
        self.assertEqual(c.requests, [])
        self.assertEqual(c.pending_messages, c.items)

    def test_only_utterance_and_clear_during_playback(self):
        p, c = self.panel, self.ctrl
        c.active_message_id = "a"
        c.pending_messages = []  # Clear does not stop or hide the current utterance.
        with patch("lindoma.ui.i18n._active", "ru"):
            p.sync_playback_state("", "playing")
            self.assertTrue(p.skip_btn.isEnabled())
            self.assertFalse(p.clear_btn.isEnabled())
            self.assertIn("текущую", p.skip_btn.accessibleDescription())
            p.skip_btn.click()
            self.assertEqual(c.accepted, ["a"])
            self.assertFalse(p.skip_btn.isEnabled())
            self.assertIn("Прерываю", p.status_label.text())
            p.skip_btn.click()
            self.assertEqual(c.requests, ["a"])

    def test_click_never_skips_pending_or_next_even_if_card_changes(self):
        p, c = self.panel, self.ctrl
        c.active_message_id = "a"
        p.sync_playback_state("", "playing")
        self.assertTrue(p.skip_btn.isEnabled())
        QTest.mousePress(p.skip_btn, Qt.MouseButton.LeftButton)
        c.active_message_id, c.inflight_message = "b", c.items[1]
        c.pending_messages = c.items[1:]
        p.sync_playback_state("", "playing")
        QTest.mouseRelease(p.skip_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(c.requests, ["a"])
        self.assertEqual(c.accepted, [])
        self.assertEqual(c.pending_messages, c.items[1:])
        QTest.keyClick(p.skip_btn, Qt.Key.Key_Space)
        self.assertEqual(c.accepted, ["b"])

    def test_drag_out_and_reentry_cannot_retarget_skip(self) -> None:
        p, c = self.panel, self.ctrl
        c.active_message_id = "a"
        p.sync_playback_state("", "playing")
        btn = p.skip_btn
        inside, outside = btn.rect().center(), QPoint(-10, -10)
        QTest.mousePress(btn, Qt.MouseButton.LeftButton, pos=inside)
        QTest.mouseMove(btn, outside)
        self.assertFalse(btn.isDown())
        c.active_message_id, c.inflight_message = "b", c.items[1]
        c.pending_messages = c.items[1:]
        p.sync_playback_state("", "playing")
        QTest.mouseMove(btn, inside)
        self.assertTrue(btn.isDown())
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, pos=inside)
        self.assertEqual(c.requests, ["a"])
        self.assertEqual(c.accepted, [])
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        self.assertEqual(c.accepted, ["b"])

    def test_rebind_during_press_does_not_cancel_new_controller(self) -> None:
        p, old = self.panel, self.ctrl
        old.active_message_id = "a"
        p.sync_playback_state("", "playing")
        QTest.mousePress(p.skip_btn, Qt.MouseButton.LeftButton)
        replacement = Playback()
        replacement.active_message_id, replacement.inflight_message = "b", replacement.items[1]
        p.set_controller(replacement)
        QTest.mouseRelease(p.skip_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(old.requests, [])
        self.assertEqual(replacement.requests, [])
        p.skip_btn.click()
        self.assertEqual(replacement.accepted, ["b"])

    def test_disabled_during_press_cannot_cancel_new_message(self) -> None:
        p, c = self.panel, self.ctrl
        c.active_message_id = "a"
        p.sync_playback_state("", "playing")
        QTest.mousePress(p.skip_btn, Qt.MouseButton.LeftButton)
        p.set_controls_enabled(False)
        c.active_message_id, c.inflight_message = "b", c.items[1]
        p.sync_playback_state("", "playing")
        p.set_controls_enabled(True)
        QTest.mouseRelease(p.skip_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(c.requests, [])
        p.skip_btn.click()
        self.assertEqual(c.accepted, ["b"])

    def test_focus_loss_cancels_keyboard_press(self) -> None:
        p, c = self.panel, self.ctrl
        c.active_message_id = "a"
        p.sync_playback_state("", "playing")
        p.skip_btn.setFocus()
        QTest.keyPress(p.skip_btn, Qt.Key.Key_Space)
        p.pause_btn.setFocus()
        self.app.processEvents()
        c.active_message_id, c.inflight_message = "b", c.items[1]
        p.sync_playback_state("", "playing")
        QTest.keyRelease(p.skip_btn, Qt.Key.Key_Space)
        self.assertEqual(c.requests, [])
        p.skip_btn.click()
        self.assertEqual(c.accepted, ["b"])

    def test_double_click_cannot_cancel_successor(self) -> None:
        p, c = self.panel, self.ctrl
        c.active_message_id = "a"
        p.sync_playback_state("", "playing")
        QTest.mouseClick(p.skip_btn, Qt.MouseButton.LeftButton)
        c.active_message_id, c.inflight_message = "b", c.items[1]
        p.sync_playback_state("", "playing")
        QTest.mouseDClick(p.skip_btn, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(p.skip_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(c.accepted, ["a"])
        QTest.mouseClick(p.skip_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(c.accepted, ["a", "b"])

    def test_queued_tail_survives_skip_paused_or_running(self):
        p, c = self.panel, self.ctrl
        c.paused = True  # Pause applies at the end of the current clip.
        c.active_message_id = "a"
        p.sync_playback_state("", "playing")
        p.skip_btn.click()
        self.assertEqual(c.accepted, ["a"])
        self.assertEqual(c.pending_messages, c.items)
        c.active_message_id, c.inflight_message = None, None
        c.pending_messages = c.items[1:]
        p.sync_playback_state("", "paused")
        self.assertFalse(p.skip_btn.isEnabled())
        self.assertTrue(p.clear_btn.isEnabled())
        p.skip_btn.click()
        self.assertEqual(c.requests, ["a"])

    def test_drop_summary_distinguishes_received_from_not_captured(self):
        p, c = self.panel, self.ctrl
        c.drop_counts = {"stale": 3, "cooldown": 2, "queue_full": 1, "<private>": 1}
        with patch("lindoma.ui.i18n._active", "ru"):
            p._sync_from_controller()
            self.assertIn("после получения: 7", p.drops.text())
            self.assertIn("устарели: 3", p.drops.text())
            self.assertIn("повтор от зрителя: 2", p.drops.text())
            self.assertIn("переполнена очередь: 1", p.drops.toolTip())
            self.assertNotIn("private", p.drops.toolTip())
        c.drop_counts = {}
        p._sync_from_controller()
        self.assertTrue(p.drops.isHidden())

    def test_button_interrupts_real_worker_and_history_contains_only_success(self):
        import asyncio
        import threading
        import time
        from unittest.mock import Mock
        from lindoma.core.message_filters import FilterSettings
        from lindoma.core.runtime import SimpleModeController
        from lindoma.core.stream_buffer import StreamOptions
        from lindoma.ui.queue_panel import QueuePanel
        from lindoma.ui.spoken_history import SpokenHistory

        entered = threading.Event()
        requested = threading.Event()
        completed, starts, errors = [], [], []

        def play(wav, volume, *, cancel):
            starts.append(wav)
            if wav == b"first":
                entered.set()
                if cancel.wait(2):
                    requested.set()
                    return
            completed.append(wav)

        c = SimpleModeController(engines={"piper": object()}, player=play,
                                 filter_settings=FilterSettings(cooldown_seconds=0))
        c._log = Mock()
        c.options = StreamOptions(depth=1)
        c._voice_id, c._engine_name = "test", "piper"
        c._synthesize = lambda text, voice: (text.encode(), False)
        async def drive():
            q = asyncio.Queue()
            feed = c._make_handler(q)
            for value in ("first", "second", "third"):
                feed(SimpleNamespace(user="test", message=value))
            q.put_nowait(None)
            await c._worker(q, c._voice_id, asyncio.Event())
        def worker():
            try:
                asyncio.run(drive())
            except Exception as exc:
                errors.append(exc)
        worker_thread = threading.Thread(target=worker, daemon=True)
        c._thread = worker_thread
        p = QueuePanel(None, c)
        h = SpokenHistory(c)
        self.addCleanup(p.close)
        self.addCleanup(h.close)
        with patch("lindoma.core.runtime.get_voice_tuning", return_value=SimpleNamespace(volume=.0001)):
            worker_thread.start()
            self.assertTrue(entered.wait(2))
            p.sync_playback_state("", "playing")
            self.assertTrue(p.skip_btn.isEnabled())
            p.skip_btn.click()
            start = time.monotonic()
            self.assertTrue(requested.wait(1), "clip cancellation not propagated")
            self.assertLess(time.monotonic() - start, 1)
            worker_thread.join(3)
        self.assertFalse(worker_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(starts, [b"first", b"second", b"third"])
        self.assertEqual(completed, [b"second", b"third"])
        self.assertEqual(c.played, 2)
        self.assertEqual(c.drop_counts, {"skipped": 1})
        h.refresh()
        self.assertEqual(h.items.count(), 2)
        self.assertTrue(h.items.item(0).text().endswith("\nthird"))
        self.assertTrue(h.items.item(1).text().endswith("\nsecond"))
