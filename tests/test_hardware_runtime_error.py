"""A manually selected unavailable compute backend never appears as a token/network error."""

import unittest

from lindoma.core.runtime import SimpleModeController
from lindoma.hardware.performance import PerformanceUnavailable


class PerformanceRuntimeError(unittest.TestCase):
    def test_explicit_error_is_safe_and_actionable(self):
        ctrl = SimpleModeController()
        result = ctrl._safe_fatal_status(PerformanceUnavailable("sensitive path"))
        self.assertIn("Производительность", result)
        self.assertNotIn("sensitive", result)
