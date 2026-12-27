from __future__ import annotations

import asyncio
import json
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lindoma.chat.listeners import ChatMessage
from lindoma.core.chorus import MAX_CANDIDATES, MAX_MEMBERS
from lindoma.core.diagnostics import _safe_event
from lindoma.core.focus_mode import FocusSettings
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import StreamOptions


class ChorusGrouping(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.ctrl = SimpleModeController(engines={"piper": Mock()},
                                         filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0))
        self.ctrl.options = StreamOptions(group_duplicates=True)
        self.ctrl._thread = threading.current_thread()
        self.ctrl._log = Mock()
        self.ctrl._synthesize = lambda text, voice: (text.encode(), False)
        self.audio: list[bytes] = []
        self.ctrl._play_current = self.audio.append
        self.queue: asyncio.Queue[tuple[str, str, str, float] | None] = asyncio.Queue()
        self.handle = self.ctrl._make_handler(self.queue)

    def send(self, user: str, text: str = "привет", **roles: object) -> None:
        self.handle(ChatMessage(user, text, datetime(2000, 1, 1, tzinfo=timezone.utc), "twitch", **roles))

    async def play(self) -> int:
        self.queue.put_nowait(None)
        return await self.ctrl._worker(self.queue, self.ctrl._voice_id, asyncio.Event())

    async def test_many_viewers_fifo_accounting_history(self) -> None:
        self.send("u1")
        self.send("u2", "другая фраза")
        for i in range(3, 22):
            self.send(f"u{i}")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [20, 1])
        self.assertEqual(self.ctrl.drop_counts, {"duplicate_grouped": 19})
        self.assertEqual(await self.play(), 2)
        self.assertEqual(self.audio, ["привет".encode(), "другая фраза".encode()])
        self.assertEqual(len(self.ctrl.played_history), 2)
        self.assertEqual(self.ctrl._log.chat_message_received.call_count, 21)
        self.assertEqual(self.ctrl._log.message_dropped.call_count, 19)
        self.assertTrue(all(not call.kwargs["user"] and not call.kwargs["text"]
                            for call in self.ctrl._log.message_dropped.call_args_list))
        self.assertEqual(_safe_event({"event": "message_dropped", "reason": "duplicate_grouped", "user": "private"}),
                         {"event": "message_dropped", "reason": "duplicate_grouped"})

    async def test_disabled_same_viewer_roles_and_truncation(self) -> None:
        self.send("u1")
        self.send("U1")  # Same display name, case-insensitively; not a chorus.
        self.send("u2", is_mod=True)
        self.send("u3", is_vip=True)
        self.send("u4", badges=["broadcaster"])
        self.send("u5", "привет ")
        self.send("u6", "привет 1")
        self.send("u7", "привет 2")
        self.ctrl.options = StreamOptions(group_duplicates=False)
        self.send("u8")
        self.assertEqual(len(self.ctrl.pending_messages), 9)
        self.assertFalse(self.ctrl.drop_counts)
        self.assertEqual(await self.play(), 9)

    async def test_fixed_window_and_expired_leader(self) -> None:
        # Arrival window does not extend when a duplicate joins.
        with patch("lindoma.core.runtime.time.perf_counter", side_effect=[1.0, 3.5, 4.5]):
            self.send("u1")
            self.send("u2")
            self.send("u3")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [2, 1])
        # An expired leader may not absorb a new message in the same wall window.
        for mid in self.ctrl._age_received:
            self.ctrl._age_received[mid] -= 100
        self.ctrl._filter.settings.max_message_age_s = 1
        with patch("lindoma.core.runtime.time.perf_counter", return_value=5.0):
            self.send("u4")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [2, 1, 1])
        self.assertEqual(await self.play(), 1)
        self.assertEqual(self.ctrl.drop_counts["stale"], 2)

    async def test_skip_clear_and_revision(self) -> None:
        self.send("u1")
        self.send("u2")
        self.assertTrue(self.ctrl.skip_waiting(self.ctrl.pending_messages[0].message_id))
        self.send("u3")
        self.ctrl.clear()
        self.send("u4")
        self.ctrl.invalidate_chorus()
        self.send("u5")
        self.ctrl._model_revision += 1
        self.send("u6")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [1, 1, 1])
        self.assertEqual(await self.play(), 3)
        self.assertEqual(self.ctrl.drop_counts, {"duplicate_grouped": 1, "skipped": 1, "cleared": 1})

    async def test_focus_update_does_not_group_across_admission_snapshot(self) -> None:
        self.ctrl.set_focus(FocusSettings(enabled=True, prefixes=("ведущий",)))
        self.send("u1", "ведущий привет")
        self.send("u2", "ведущий привет")
        self.ctrl.set_focus(FocusSettings(enabled=True, prefixes=("ведущий", "админ")))
        self.send("u3", "ведущий привет")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [2, 1])

    async def test_delayed_old_focus_snapshot_cannot_seed_new_chorus(self) -> None:
        self.ctrl.set_focus(FocusSettings(enabled=True, prefixes=("ведущий",)))
        fake = Mock()
        fake.is_running.return_value = True
        self.ctrl._loop = fake
        self.send("u1", "ведущий привет")
        callback, *args = fake.call_soon_threadsafe.call_args.args
        self.ctrl.set_focus(FocusSettings(enabled=True, prefixes=("ведущий", "админ")))
        callback(*args)
        self.ctrl._loop = None
        self.send("u2", "ведущий привет")
        self.send("u3", "ведущий привет")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [1, 2])

    async def test_inflight_never_absorbs_arrival(self) -> None:
        self.send("u1")
        self.ctrl._claim_pending(self.ctrl.pending_messages[0].message_id)
        self.send("u2")
        self.send("u3")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [1, 2])
        self.assertEqual(await self.play(), 2)

    async def test_arrivals_during_playback_and_pause(self) -> None:
        self.send("u1")
        loop = asyncio.get_running_loop()
        entered = threading.Event()

        def arrive() -> None:
            self.ctrl.pause()
            self.send("u2")
            self.send("u3")
            self.queue.put_nowait(None)
            entered.set()

        def player(audio: bytes) -> None:
            self.audio.append(audio)
            if len(self.audio) == 1:
                loop.call_soon_threadsafe(arrive)
                if not entered.wait(timeout=2):
                    raise RuntimeError("test intake blocked")
                self.ctrl.resume()

        self.ctrl._play_current = player
        self.assertEqual(await self.ctrl._worker(self.queue, self.ctrl._voice_id, asyncio.Event()), 2)
        self.assertEqual(self.ctrl.drop_counts, {"duplicate_grouped": 1})
        self.assertEqual(len(self.ctrl.played_history), 2)

    async def test_stop_discard_cannot_suppress_a_successor(self) -> None:
        self.send("u1")
        self.send("u2")
        self.ctrl._discard_waiting("stopped", include_current=True)
        self.assertFalse(self.ctrl._chorus.candidates)
        self.send("u3")
        self.assertEqual(self.ctrl.pending_messages[0].group_count, 1)
        self.assertEqual(await self.play(), 1)
        self.assertEqual(self.ctrl.drop_counts, {"duplicate_grouped": 1, "stopped": 1})

    async def test_moderation_replacements_and_cooldown(self) -> None:
        self.ctrl._filter.settings.swear_words = ["fixtureone", "fixturetwo"]
        self.ctrl._filter.settings.swear_mode = "replace"
        self.ctrl._filter.settings.swear_replacement = "замена"
        self.send("u1", "fixtureone")
        self.send("u2", "fixturetwo")
        self.send("u3", "fixtureone")
        self.send("u4", "замена")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [1] * 4)
        self.ctrl._filter.settings.cooldown_seconds = 100
        self.send("u5")
        self.send("u6")
        self.send("u6")
        self.assertEqual(self.ctrl.drop_counts, {"duplicate_grouped": 1, "cooldown": 1})
        self.assertEqual(await self.play(), 5)

    async def test_bounded_candidates_and_members(self) -> None:
        with patch("lindoma.core.runtime.time.perf_counter", return_value=1.0):
            for i in range(MAX_MEMBERS + 1):
                self.send(f"user{i}")
            for i in range(MAX_CANDIDATES + 20):
                self.send(f"other{i}", f"отличается {i}")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages[:2]], [MAX_MEMBERS, 1])
        self.assertLessEqual(len(self.ctrl._chorus.candidates), MAX_CANDIDATES)

    async def test_silero_numbers_and_final_replacement(self) -> None:
        self.ctrl._engine_name = "silero"
        self.ctrl._voice_id = "silero_ru_baya"
        self.ctrl._engines["silero"] = Mock()
        self.send("u1", "42")
        self.send("u2", "42")
        self.send("u3", "43")
        self.send("u4", "сорок два")  # Same phonetics as 42, different original.
        self.ctrl._filter.settings.swear_words = ["пятьдесят"]
        self.ctrl._filter.settings.swear_mode = "replace"
        self.ctrl._filter.settings.swear_replacement = "замена"
        self.send("u5", "50")
        self.send("u6", "50")
        self.assertEqual([m.group_count for m in self.ctrl.pending_messages], [2, 1, 1, 1, 1])
        self.assertEqual(await self.play(), 5)

    async def test_queue_full_and_dense_arrivals(self) -> None:
        self.queue = asyncio.Queue(maxsize=3)
        self.handle = self.ctrl._make_handler(self.queue)
        with patch("lindoma.core.runtime.time.perf_counter", return_value=1.0):
            self.send("u1")
            self.send("u2", "другая фраза")
            self.send("u3", "третья фраза")
            self.send("u4")
            self.assertEqual(self.queue.qsize(), 3)
            self.send("u5", "четвёртая фраза")
            self.send("u6")
        self.assertEqual(self.ctrl.drop_counts, {"duplicate_grouped": 1, "queue_full": 2})
        await asyncio.sleep(0)
        self.assertEqual([m.message for m in self.ctrl.pending_messages],
                         ["третья фраза", "четвёртая фраза", "привет"])
        # Use the worker with a distinct sentinel slot (bounded queue already full).
        self.queue = asyncio.Queue()
        for item in self.ctrl.pending_messages:
            self.queue.put_nowait((item.user, item.message, item.message_id, self.ctrl._received[item.message_id]))
        self.assertEqual(await self.play(), 3)


class ChorusSettings(unittest.TestCase):
    def test_save_load_validate_window(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            with patch("lindoma.core.stream_buffer.current", return_value=SimpleNamespace(settings_file=path)):
                self.assertFalse(StreamOptions.load().group_duplicates)
                options = StreamOptions(group_duplicates=True, group_window_s=5)
                options.save()
                self.assertEqual(StreamOptions.load(), options)
                path.write_text(json.dumps({"stream_audio": {"group_duplicates": "true", "group_window_s": 999}}))
                self.assertEqual(StreamOptions.load(), StreamOptions())



class ChorusQueueUi(unittest.TestCase):
    def test_group_count_on_card_and_separate_drop_count(self) -> None:
        from PyQt6.QtWidgets import QApplication
        from lindoma.core.runtime import PendingMessage
        from lindoma.ui.queue_panel import QueueCard, QueuePanel, _card_key

        app = QApplication.instance() or QApplication([])
        first = PendingMessage("viewer", "hello", message_id="fixture")
        grouped = PendingMessage("viewer", "hello", message_id="fixture", group_count=20)
        self.assertNotEqual(_card_key(first), _card_key(grouped))
        card = QueueCard(grouped)
        self.assertEqual(card._body.text(), "hello")
        self.assertIn("×20", card._status_icon.text())
        card.set_current(True)
        self.assertIn("×20", card._status_icon.text())
        self.assertIn("×20", card.accessibleName())
        panel = QueuePanel(None)
        panel._sync_drops({"duplicate_grouped": 19})
        self.assertIn("19", panel.drops.text())
        self.assertNotIn("0", panel.drops.text())
        panel._sync_drops({"duplicate_grouped": 19, "queue_full": 2})
        text = panel.drops.text()
        self.assertIn("19", text)
        self.assertIn(": 2", text)
        self.assertNotIn("21", text)
        card.deleteLater()
        panel.deleteLater()
        app.processEvents()
