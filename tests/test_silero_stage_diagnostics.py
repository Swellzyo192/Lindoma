import unittest

from lindoma.core.diagnostics import _safe_event


class SileroStageDiagnostics(unittest.TestCase):
    def test_error_types_and_safe_stages(self):
        for stage in (
            "request",
            "normalization",
            "accent",
            "model_input",
            "model_system",
            "audio",
            "protocol",
            "cancel",
            "timeout",
        ):
            row = _safe_event(
                {
                    "event": "silero_failure",
                    "stage": stage,
                    "engine": "silero",
                    "message_id": "abcdef12:8",
                    "error_type": "SileroTextError",
                    "text": "PRIVATE",
                    "path": "PRIVATE",
                    "detail": "PRIVATE",
                }
            )
            self.assertEqual(
                row,
                {
                    "event": "silero_failure",
                    "stage": stage,
                    "engine": "silero",
                    "sequence": 8,
                    "error_type": "SileroTextError",
                },
            )

    def test_unknown_stages_and_opaque_id_dont_export(self):
        self.assertEqual(
            _safe_event(
                {
                    "event": "silero_failure",
                    "stage": "PRIVATE",
                    "message_id": "PRIVATE:1",
                    "scope": "PRIVATE",
                }
            ),
            {"event": "silero_failure"},
        )

    def test_repair_uses_fixed_outcome(self):
        self.assertEqual(
            _safe_event(
                {
                    "event": "silero_repair",
                    "stage": "model_input",
                    "outcome": "ok",
                    "engine": "silero",
                    "scope": "test",
                    "raw_text": "PRIVATE",
                }
            ),
            {
                "event": "silero_repair",
                "stage": "model_input",
                "outcome": "ok",
                "engine": "silero",
                "scope": "test",
            },
        )

    def test_selfcheck_exports_only_fixed_cases(self):
        row = _safe_event(
            {
                "event": "silero_selfcheck",
                "case": 4,
                "engine": "silero",
                "stage": "not_ready",
                "outcome": "error",
                "duration_ms": 42,
                "text": "PRIVATE",
                "path": "PRIVATE",
            }
        )
        self.assertEqual(
            row,
            {
                "event": "silero_selfcheck",
                "case": 4,
                "engine": "silero",
                "stage": "not_ready",
                "outcome": "error",
                "duration_ms": 42,
            },
        )
        self.assertNotIn("case", _safe_event({"event": "silero_selfcheck", "case": 5}))
