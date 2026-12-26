"""Actual stream handler queues only filtered text, including when DEBUG is enabled."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from lindoma.core.filter_presets import PRESETS
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController


class StreamFilterPipeline(unittest.TestCase):
    def test_platform_preset_skip_never_logs_or_queues_raw_text(self):
        preset = next(p for p in PRESETS if p.id == "twitch_profanity")
        term = preset.terms[0]
        statuses = []
        ctrl = SimpleModeController(
            platform="twitch",
            filter_settings=FilterSettings(preset_ids=[preset.id]),
            on_status=lambda text, kind: statuses.append(text),
        )
        ctrl._log = Mock()
        queue = asyncio.Queue()
        ctrl._make_handler(queue)(SimpleNamespace(message=term, user="private-viewer"))
        self.assertTrue(queue.empty())
        ctrl._log.message_dropped.assert_called_once()
        self.assertNotIn(term, str(ctrl._log.message_dropped.call_args))
        self.assertNotIn("private-viewer", str(ctrl._log.message_dropped.call_args))
        self.assertNotIn(term, " ".join(statuses))

    def test_custom_signal_queued_instead(self):
        preset = next(p for p in PRESETS if p.id == "youtube_profanity")
        term = preset.terms[0]
        ctrl = SimpleModeController(
            platform="youtube",
            filter_settings=FilterSettings(
                preset_ids=[preset.id],
                swear_mode="replace",
                swear_replacement="слово скрыто фильтром",
            ),
        )
        ctrl._log = Mock()
        queue = asyncio.Queue()
        ctrl._make_handler(queue)(SimpleNamespace(message=term, user="viewer"))
        self.assertEqual(queue.get_nowait()[1], "слово скрыто фильтром")
        self.assertNotIn(term, str(ctrl._log.chat_message_received.call_args))
