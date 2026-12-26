import unittest

from scripts.analyze_logs import render_text, summarize


class DeliveryAccounting(unittest.TestCase):
    def test_explicit_drops_are_not_double_counted(self):
        def event(kind, mid, **kw):
            return dict(event=kind, message_id=f"run:{mid}", **kw)

        records = [event("chat_message_received", i) for i in range(1, 6)] + [
            event("message_dropped", 1, reason="cooldown"),
            event("synthesis_completed", 2),
            event("message_dropped", 2, reason="skipped"),
            event("synthesis_failed", 3),
            event("message_dropped", 3, reason="synthesis_failed"),
            event("synthesis_completed", 4),
            event("playback_completed", 4),
            {"event": "message_dropped", "reason": "filter"},  # legacy, not received
        ]
        report = summarize(records, 0)
        self.assertEqual(
            report["delivery_by_capture"],
            dict(played=1, dropped=3, failed=0, pending_or_unobserved=1),
        )
        self.assertIn("received 5 = played 1 + dropped 3", render_text(report))

    def test_sanitized_ordinals_reset_between_sessions(self):
        records = []
        for terminal in ["playback_completed", "message_dropped"]:
            records.extend(
                [
                    {"event": "session_started"},
                    {"event": "chat_message_received", "sequence": 1},
                    {"event": terminal, "sequence": 1},
                ]
            )
        self.assertEqual(
            summarize(records, 0)["delivery_by_capture"],
            dict(played=1, dropped=1, failed=0, pending_or_unobserved=0),
        )

    def test_old_log_without_ids_uses_old_estimate(self):
        records = [
            {"event": "chat_message_received"},
            {"event": "message_dropped", "reason": "filter"},
        ]
        report = summarize(records, 0)
        self.assertIsNone(report["delivery_by_capture"])
        self.assertIn("in-flight/unprocessed 1", render_text(report))
