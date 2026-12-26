"""Safe localized text for preview/test errors."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch


class SileroStatusPrivacy(unittest.TestCase):
    def test_silero_status_never_renders_supplied_exception_text(self):
        try:
            from lindoma.ui.silero_status import log_silero_failure, silero_failure_message
        except ImportError:
            self.skipTest("GUI imports unavailable")
        for stage in ("model_input", "audio", "cancel", "PRIVATE"):
            exc = SimpleNamespace(stage_code=stage)
            with patch("lindoma.core.logger.get_event_logger") as logger:
                log_silero_failure(exc, "test")
                fields = logger.return_value.log.call_args.kwargs
                self.assertEqual(fields["scope"], "test")
                self.assertNotIn("PRIVATE", str(fields))
            self.assertNotIn("PRIVATE", silero_failure_message(exc))
