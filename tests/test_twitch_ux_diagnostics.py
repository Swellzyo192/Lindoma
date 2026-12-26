"""Non-Qt checks of account diagnostic privacy and the worker write boundary."""

import threading
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

_spec = spec_from_file_location(
    "twitch_ui_fields", Path(__file__).resolve().parents[1] / "src/lindoma/ui/twitch_connection.py"
)
ui = module_from_spec(_spec)
_spec.loader.exec_module(ui)


class TwitchDiagnosticPrivacyTests(unittest.TestCase):
    def test_only_known_enums_may_cross(self):
        for value in (None, {}, [], "sensitive-private-identifier"):
            self.assertIsNone(ui.event_fields(value, "ok"))
            self.assertIsNone(ui.event_fields("authorize", value))
            self.assertEqual(
                ui.event_fields("verify", "error", value),
                {"action": "verify", "outcome": "error", "error_code": "unexpected"},
            )
            self.assertEqual(
                ui.event_fields("verify", "ok", value), {"action": "verify", "outcome": "ok"}
            )
        self.assertEqual(ui.event_fields("verify", "error", "denied")["error_code"], "denied")

    def test_event_is_written_off_caller_thread_without_identifiers(self):
        done = threading.Event()
        results = []

        def record(event, **fields):
            results.append((threading.current_thread(), event, fields))
            done.set()

        with patch("lindoma.core.logger.get_logger") as logger:
            logger.return_value.log.side_effect = record
            ui.log_account_action("authorize", "error", "sensitive-private-identifier")
            self.assertTrue(done.wait(2))
        worker, event, fields = results[0]
        self.assertIsNot(worker, threading.current_thread())
        self.assertEqual(event, "twitch_account_action")
        self.assertEqual(
            fields, {"action": "authorize", "outcome": "error", "error_code": "unexpected"}
        )
