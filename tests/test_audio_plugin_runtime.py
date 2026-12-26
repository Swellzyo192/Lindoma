"""Desktop audio stage: actual controller worker, fake synth and audio output."""
import asyncio
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock

from lindoma.core.runtime import DEFAULT_VOICE, SimpleModeController
from lindoma.core.message_filters import FilterSettings
from lindoma.core.stream_buffer import AgeClock


class PluginRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def controller(self, process, *, age_clock=None, ttl=20.0):
        player = Mock()
        statuses = []
        controller = SimpleModeController(
            engines={"piper": object()}, player=player, live_audio_processor=process,
            on_status=lambda text, kind: statuses.append(text),
            filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=ttl),
        )
        if age_clock is not None:
            controller._age_clock = age_clock
        controller._synthesize = Mock(return_value=(b"base", False))
        queue = asyncio.Queue()
        # Register messages through the production handler (including both
        # physical arrival and logical freshness timestamps). Directly populating
        # _pending bypasses the state that the worker's TTL policy requires.
        receive = controller._make_handler(queue)
        for item in ("a", "b"):
            receive(SimpleNamespace(user=item, message="words"))
        queue.put_nowait(None)
        return controller, queue, player, statuses

    async def test_each_clip_converted_before_play(self):
        process = Mock(return_value=b"converted")
        ctl, queue, player, _ = self.controller(process)
        count = await ctl._worker(queue, DEFAULT_VOICE, asyncio.Event())
        self.assertEqual(count, 2)
        self.assertEqual(process.call_count, 2)
        process.assert_called_with(b"base", scope="live", cancel=ctl._thread_stop, on_fallback=ANY)
        self.assertEqual([x.args[0] for x in player.call_args_list], [b"converted"] * 2)

    async def test_conversion_failure_never_plays_or_reroutes(self):
        ctl, queue, player, statuses = self.controller(Mock(side_effect=RuntimeError("secret-url")))
        self.assertEqual(await ctl._worker(queue, DEFAULT_VOICE, asyncio.Event()), 0)
        player.assert_not_called()
        self.assertEqual(ctl._synthesize.call_count, 2)
        self.assertNotIn("secret-url", " ".join(statuses))

    async def test_stop_during_conversion_discards_late_audio(self):
        entered = threading.Event()

        def processor(wav, *, scope, cancel, on_fallback):
            entered.set()
            cancel.wait(2)
            return b"late"

        ctl, queue, player, _ = self.controller(processor)
        job = asyncio.create_task(ctl._worker(queue, DEFAULT_VOICE, asyncio.Event()))
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        ctl._thread_stop.set()
        self.assertEqual(await asyncio.wait_for(job, 2), 0)
        player.assert_not_called()

    async def test_stale_after_conversion_is_dropped(self):
        # No wall-clock sleeps or scheduler-dependent thresholds: the first
        # message is fresh when it enters conversion, but expires there. The
        # next queued message now expires before synthesis.
        tick = [0.0]
        age_clock = AgeClock(lambda: tick[0])

        def slow(wav, **kwargs):
            tick[0] += .15
            return b"converted"

        processor = Mock(side_effect=slow)
        ctl, queue, player, _ = self.controller(processor, age_clock=age_clock, ttl=.1)
        self.assertEqual(await ctl._worker(queue, DEFAULT_VOICE, asyncio.Event()), 0)
        ctl._synthesize.assert_called_once()
        processor.assert_called_once()
        player.assert_not_called()
        self.assertEqual(ctl._dropped_by_reason["stale"], 2)

    async def test_explicit_fallback_status_redacts_reason(self):
        def bypass(wav, *, on_fallback, **kwargs):
            on_fallback("sensitive-data")
            return wav
        ctl, queue, player, statuses = self.controller(bypass)
        self.assertEqual(await ctl._worker(queue, DEFAULT_VOICE, asyncio.Event()), 2)
        self.assertIn("RVC", " ".join(statuses))
        self.assertNotIn("sensitive-data", " ".join(statuses))
        self.assertEqual([x.args[0] for x in player.call_args_list], [b"base"] * 2)
