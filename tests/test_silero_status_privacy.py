"""Safe localized text for preview/test errors."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class SileroStatusPrivacy(unittest.TestCase):
    def test_silero_status_never_renders_supplied_exception_text(self):
        try:
            from lindoma.ui.silero_status import silero_failure_message, log_silero_failure
        except ImportError:
            self.skipTest("GUI imports unavailable")
        for stage in ("model_input","audio","cancel", "PRIVATE"):
            exc = SimpleNamespace(stage_code=stage)
            with patch("lindoma.core.logger.get_event_logger") as logger:
                log_silero_failure(exc, "test")
                fields=logger.return_value.log.call_args.kwargs
                self.assertEqual(fields["scope"],"test")
                self.assertNotIn("PRIVATE",str(fields))
            self.assertNotIn("PRIVATE",silero_failure_message(exc))
