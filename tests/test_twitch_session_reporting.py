"""Safe user-facing diagnostics for session failures (no actual Twitch calls)."""

import unittest

from lindoma.chat.twitch_session import (
    TwitchChannelError,
    TwitchSessionError,
    normalize_twitch_channel,
)
from lindoma.core.diagnostics import _safe_event
from lindoma.core.runtime import SimpleModeController


class SessionReporting(unittest.TestCase):
    def test_normalize_login_or_url(self):
        for value in (
            "Sample_Channel",
            "#Sample_Channel",
            "@Sample_Channel",
            "https://www.twitch.tv/Sample_Channel?private=value",
            "twitch.tv/Sample_Channel",
            "https://www.twitch.tv/popout/Sample_Channel/chat",
        ):
            self.assertEqual(normalize_twitch_channel(value), "sample_channel")
        for value in (
            "https://evil.example/sample",
            "https://twitch.tv.evil.example/sample",
            "https://twitch.tv/user:password@other.example",
            "https://twitch.tv/videos/123",
        ):
            with self.assertRaises(TwitchChannelError):
                normalize_twitch_channel(value)

    def test_typed_errors_do_not_echo_raw_values(self):
        ctrl = SimpleModeController()
        for code in (
            "auth",
            "forbidden",
            "conflict",
            "api",
            "channel_not_found",
            "invalid_channel",
            "unexpected",
        ):
            status = ctrl._safe_fatal_status(TwitchSessionError(code, "PRIVATE_TOKEN"))
            self.assertNotIn("PRIVATE_TOKEN", status)
            self.assertNotEqual(status, "RuntimeError")

    def test_export_retains_safe_stage_metadata_only(self):
        rec = _safe_event(
            dict(
                event="twitch_session_stage",
                stage="channel_lookup",
                outcome="error",
                error_code="api",
                platform="twitch",
                token="PRIVATE",
                url="PRIVATE",
                channel="PRIVATE",
            )
        )
        self.assertEqual(
            rec,
            dict(
                event="twitch_session_stage",
                stage="channel_lookup",
                outcome="error",
                error_code="api",
                platform="twitch",
            ),
        )
        rec = _safe_event(
            dict(
                event="session_failure",
                stage="voice_prepare",
                engine="silero",
                error_type="SileroNotReadyError",
                text="PRIVATE",
            )
        )
        self.assertEqual(
            rec,
            dict(
                event="session_failure",
                stage="voice_prepare",
                engine="silero",
                error_type="SileroNotReadyError",
            ),
        )

    def test_terminal_failure_is_safe_and_distinct_in_gui(self):
        from unittest.mock import AsyncMock

        messages = []
        for code in ("forbidden", "channel_not_found", "auth"):
            events = []
            ctrl = SimpleModeController(on_status=lambda text, kind: events.append((text, kind)))
            ctrl.distinguish_terminal_errors = True
            ctrl._run = AsyncMock(side_effect=TwitchSessionError(code, "PRIVATE_TOKEN"))
            ctrl._thread_main("test", "test")
            self.assertEqual([kind for text, kind in events], ["stopped", "terminal_error"])
            self.assertNotIn("PRIVATE_TOKEN", events[-1][0])
            messages.append(events[-1][0])
        self.assertIn("403", messages[0])
        self.assertEqual(len(set(messages)), 3)
