"""Loss accounting and current-clip controls via the Desktop session controller.

No network, ML models or physical playback. The native output loop itself is
exercised with deterministic mock PortAudio writes.
"""

import asyncio
import sys
import threading
import time
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import DEFAULT_VOICE, SimpleModeController
from lindoma.core.stream_buffer import StreamOptions


class LocalListener:
    def __init__(self):
        self.open = threading.Event()

    def set_event_listener(self, listener):
        self.callback = listener.on_message

    async def connect(self, channel):
        self.open.set()

    async def wait_disconnected(self):
        await asyncio.Event().wait()

    async def disconnect(self):
        self.open.clear()

    def push(self, text, user="viewer"):
        self.callback(SimpleNamespace(user=user, message=text))


def wait_for(predicate, timeout=4):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if predicate():
            return True
        time.sleep(0.005)
    return False


class CurrentClip(unittest.TestCase):
    def controller(self, *, player=None, depth=1, queue_size=100):
        listener = LocalListener()
        c = SimpleModeController(
            engines={"piper": SimpleNamespace()},
            listener_factory=lambda: listener,
            queue_size=queue_size,
            player=player,
            filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0),
        )
        c._synthesize = lambda text, voice: (text.encode(), False)
        c._log = Mock()
        self.addCleanup(c.stop, timeout=2)
        self.enterContext(
            patch.object(StreamOptions, "load", return_value=StreamOptions(depth=depth))
        )
        c.start("localtest", DEFAULT_VOICE)
        self.assertTrue(listener.open.wait(2))
        return c, listener

    def test_native_block_abort_preserves_prefetched_and_no_stale_skip(self):
        entered = threading.Event()
        release = threading.Event()
        entered_b = threading.Event()
        release_b = threading.Event()
        streams = []

        class FakeOutput:
            def __init__(self, **kw):
                self.blocks = []
                self.aborted = False
                streams.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def abort(self):
                self.aborted = True

            def write(self, block):
                self.blocks.append(len(block))
                if len(streams) == 1 and len(self.blocks) == 1:
                    entered.set()
                    release.wait(3)
                elif len(streams) == 2 and len(self.blocks) == 1:
                    entered_b.set()
                    release_b.wait(3)

        def read(buf, dtype):
            return np.ones(400, dtype=dtype), 1000  # 20 native 20-ms writes

        self.enterContext(
            patch.dict(
                sys.modules,
                sounddevice=SimpleNamespace(OutputStream=FakeOutput),
                soundfile=SimpleNamespace(read=read),
            )
        )
        c, l = self.controller()
        c.set_volume(0.0001)
        self.addCleanup(release_b.set)
        self.addCleanup(release.set)
        self.assertFalse(c.skip())
        l.push("one")
        self.assertTrue(entered.wait(2))
        first = c.active_message_id
        self.assertTrue(first)
        l.push("two")
        l.push("three")
        self.assertTrue(wait_for(lambda: c.ready_count == 1))
        self.assertTrue(c.skip_current(first))
        self.assertFalse(c.skip_current(first))
        release.set()
        self.assertTrue(entered_b.wait(2))
        self.assertTrue(streams[0].aborted)
        self.assertEqual(streams[0].blocks, [20])
        self.assertNotEqual(c.active_message_id, first)
        self.assertFalse(c.skip_current(first))
        release_b.set()
        self.assertTrue(wait_for(lambda: c.played == 2))
        self.assertEqual([m.message for m in c.played_history], ["two", "three"])
        self.assertEqual([x.aborted for x in streams], [True, False, False])
        self.assertTrue(c.running)
        self.assertEqual(c._dropped_by_reason, {"skipped": 1})
        self.assertEqual(c._log.playback_failed.call_count, 0)
        self.assertEqual(c._log.playback_completed.call_count, 2)

    def test_ready_b_not_held_hostage_by_future_c(self):
        first, release_a, rendering_c, release_c, heard_b = (threading.Event() for i in range(5))

        def play(wav, volume):
            if wav == b"a":
                first.set()
                release_a.wait(3)
            if wav == b"b":
                heard_b.set()

        c, l = self.controller(player=play, depth=3)

        def render(text, voice):
            if text == "c":
                rendering_c.set()
                release_c.wait(3)
            return text.encode(), False

        c._synthesize = render
        self.addCleanup(release_c.set)
        self.addCleanup(release_a.set)
        l.push("a")
        self.assertTrue(first.wait(2))
        l.push("b")
        l.push("c")
        self.assertTrue(rendering_c.wait(2))
        release_a.set()
        self.assertTrue(heard_b.wait(1), "a ready B should play before speculative C completes")
        release_c.set()
        self.assertTrue(wait_for(lambda: c.played == 3))

    def test_burst_bounded_fifo_and_per_received_terminal_disposition(self):
        commenced, release = threading.Event(), threading.Event()

        def play(wav, volume):
            if wav == b"first":
                commenced.set()
                release.wait(3)

        c, l = self.controller(player=play, queue_size=10, depth=3)
        self.addCleanup(release.set)
        l.push("first")
        self.assertTrue(commenced.wait(2))
        for i in range(160):
            l.push("item" + str(i))
        self.assertTrue(wait_for(lambda: c._dropped_by_reason.get("queue_full") == 150))
        release.set()
        self.assertTrue(wait_for(lambda: c.played == 11))
        hist = c.played_history
        self.assertEqual(
            [m.message for m in hist], ["first", *["item" + str(i) for i in range(150, 160)]]
        )
        observed = [a.kwargs["message_id"] for a in c._log.chat_message_received.call_args_list]
        dropped = [a.kwargs["message_id"] for a in c._log.message_dropped.call_args_list]
        self.assertEqual(Counter(observed), Counter(dropped + [x.message_id for x in hist]))
        self.assertEqual(len(set(observed)), 161)
        self.assertEqual(
            {a.kwargs["reason"] for a in c._log.message_dropped.call_args_list}, {"queue_full"}
        )

    def test_history_is_limited_isolated_and_retained_between_sessions(self):
        c, l = self.controller(player=lambda wav, volume: None, queue_size=200)
        for i in range(101):
            l.push(f"line{i}")
        self.assertTrue(wait_for(lambda: c.played == 101))
        c.stop()
        self.assertEqual(len(c.played_history), 100)
        self.assertEqual(c.played_history[0].message, "line1")
        self.assertEqual(c.played_history[-1].message, "line100")
        c.played_history.clear()
        self.assertEqual(len(c.played_history), 100)
        c.start("localtest", DEFAULT_VOICE)
        self.assertTrue(l.open.wait(2))

        def failed(text, voice):
            raise ValueError("fake")

        c._synthesize = failed
        l.push("failure")
        self.assertTrue(wait_for(lambda: c._dropped_by_reason.get("synthesis_failed") == 1))
        self.assertEqual(len(c.played_history), 100)
        c.clear_played_history()
        self.assertFalse(c.played_history)

    def test_stop_interrupt_is_not_played_or_skipped(self):
        entered = threading.Event()

        def play(wav, volume, *, cancel):
            entered.set()
            cancel.wait(2)

        c, l = self.controller(player=play)
        l.push("test")
        self.assertTrue(entered.wait(2))
        c.stop()
        self.assertFalse(c.played_history)
        self.assertEqual(c.played, 0)
        self.assertEqual(c._dropped_by_reason, {"stopped": 1})

    def test_no_expiry_at_zero_even_if_received_long_ago(self):
        c = SimpleModeController(
            engines={"piper": SimpleNamespace()},
            filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0),
            player=lambda wav, volume: None,
        )
        c._log = Mock()
        c._synthesize = lambda text, voice: (b"audio", False)
        q = asyncio.Queue()
        c._make_handler(q)(SimpleNamespace(message="old", user="viewer"))
        user, text, mid, _ = q.get_nowait()
        q.put_nowait((user, text, mid, time.perf_counter() - 3600))
        q.put_nowait(None)
        self.assertEqual(asyncio.run(c._worker(q, DEFAULT_VOICE, asyncio.Event())), 1)


if __name__ == "__main__":
    unittest.main()
