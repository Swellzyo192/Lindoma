"""Privacy and explicit age opt-out regressions for message flow tracing."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.core import diagnostics
from lindoma.core.logger import EventLogger
from lindoma.core.message_filters import (
    FilterSettings,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)


class MessageFlowDiagnostics(unittest.TestCase):
    def test_age_zero_roundtrip_and_preserved_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "settings.json"
            self.assertEqual(load_filter_settings(profile).max_message_age_s, 20)
            save_filter_settings(FilterSettings(max_message_age_s=0, cooldown_seconds=0), profile)
            opts = load_filter_settings(profile)
            self.assertEqual((opts.max_message_age_s, opts.cooldown_seconds), (0, 0))

    def test_safe_filter_categories(self):
        f = MessageFilter(
            FilterSettings(swear_words=["marker"], cooldown_seconds=5), clock=lambda: 0
        )
        self.assertEqual(f.check("a", "!!!").reason_code, "no_alphanumeric")
        self.assertEqual(f.check("a", "www.example.org").reason_code, "link")
        self.assertEqual(f.check("a", "marker").reason_code, "blocked_word")
        f.mark_seen("a")
        self.assertEqual(f.check("a", "first").reason_code, "cooldown")
        self.assertEqual(f.check("b", "first").reason_code, "accepted")
        g = MessageFilter(
            FilterSettings(swear_words=["marker"], swear_mode="replace", swear_replacement="marker")
        )
        self.assertEqual(g.check("a", "marker").reason_code, "replacement_invalid")

    def test_logger_capture_does_not_send_raw_text_even_with_opt_in(self):
        logger = EventLogger("test")
        with patch.object(logger, "log") as log:
            logger.chat_message_received(
                "twitch", "", "", "PRIVATE", 0, message_id="1234abcd:42", text_length=7
            )
            kwargs = log.call_args.kwargs
            self.assertEqual(kwargs["text_length"], 7)
            self.assertNotIn("text", kwargs)
            self.assertNotIn("PRIVATE", str(kwargs))

    def test_export_correlates_sequence_not_provider_identity(self):
        for kind in (
            "chat_message_received",
            "message_dropped",
            "synthesis_started",
            "playback_completed",
        ):
            record = diagnostics._safe_event(
                {
                    "event": kind,
                    "message_id": "1234abcd:42",
                    "reason": "cooldown",
                    "text": "PRIVATE",
                    "user": "PRIVATE",
                }
            )
            self.assertEqual(record["sequence"], 42)
            self.assertNotIn("PRIVATE", str(record))
            self.assertNotIn("1234abcd", str(record))
        record = diagnostics._safe_event(
            {"event": "chat_message_received", "message_id": "EXTERNAL:12"}
        )
        self.assertNotIn("sequence", record)

    def test_whitelisted_drop_counters(self):
        record = diagnostics._safe_event(
            {
                "event": "system_health",
                "dropped_by_reason": {
                    "cooldown": 12,
                    "stale": 3,
                    "skipped": 1,
                    "PRIVATE": 7,
                    "queue_full": "PRIVATE",
                    "cleared": -1,
                },
            }
        )
        self.assertEqual(record["dropped_by_reason"], {"cooldown": 12, "stale": 3, "skipped": 1})
        r = diagnostics._safe_event(
            {
                "event": "chat_capture_gap",
                "reason": "handshake_overflow",
                "platform": "twitch",
                "count": 10,
                "user": "PRIVATE",
            }
        )
        self.assertEqual(
            r,
            {
                "event": "chat_capture_gap",
                "reason": "handshake_overflow",
                "platform": "twitch",
                "count": 10,
            },
        )
