"""Desktop settings -> stream handler / test-chat submit. No network or audio."""

import asyncio
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lindoma.core.filter_presets import PRESETS
from lindoma.core.message_filters import FilterSettings, load_filter_settings, save_filter_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.text_limits import MAX_RAW_CHAT


class MessageLengthSettings(unittest.TestCase):
    def test_existing_profile_or_invalid_keys_get_500(self):
        for raw in (
            {},
            {"stream_text_limit": True, "test_text_limit": 0},
            {"stream_text_limit": 1001, "test_text_limit": "15"},
        ):
            with TemporaryDirectory() as d:
                p = Path(d) / "settings.json"
                p.write_text(json.dumps({"other": True, "filters": {**raw, "other": True}}))
                s = load_filter_settings(p)
                self.assertEqual((s.stream_text_limit, s.test_text_limit), (500, 500))
                s.stream_text_limit, s.test_text_limit = 1, 1000
                save_filter_settings(s, p)
                self.assertEqual(load_filter_settings(p), s)
                self.assertTrue(json.loads(p.read_text())["filters"]["other"])

    def test_persisted_limit_at_capture_entrypoints(self):
        with (
            TemporaryDirectory() as d,
            patch("lindoma.core.message_filters.SETTINGS_PATH", Path(d) / "settings.json"),
        ):
            for platform in ("twitch", "youtube"):
                for limit in (500, 300, 1000):
                    save_filter_settings(
                        FilterSettings(stream_text_limit=limit, test_text_limit=13)
                    )
                    c = SimpleModeController(platform=platform)
                    q = asyncio.Queue()
                    c._log = Mock()
                    c._make_handler(q)(SimpleNamespace(message="я" * 1100, user="u"))
                    self.assertEqual(q.get_nowait()[1], "я" * limit)
                    self.assertEqual(
                        c._log.chat_message_received.call_args.kwargs["text_length"], 1100
                    )

    def test_blocked_suffix_checked_even_beyond_budget_and_raw_bound(self):
        c = SimpleModeController(
            filter_settings=FilterSettings(stream_text_limit=5, swear_words=["blocked"])
        )
        q = asyncio.Queue()
        c._log = Mock()
        handle = c._make_handler(q)
        for msg in ("normal start and blocked", "z" * (MAX_RAW_CHAT + 1)):
            handle(SimpleNamespace(message=msg, user="secret-viewer"))
        self.assertTrue(q.empty())
        self.assertEqual(c.drop_counts, {"blocked_word": 1, "input_too_long": 1})
        self.assertNotIn("secret-viewer", str(c._log.mock_calls))

    def test_new_whole_word_on_cut_rechecked(self):
        p = next(x for x in PRESETS if x.id == "twitch_profanity")
        term = next(x for x in p.terms if x.isalpha())
        c = SimpleModeController(
            platform="twitch",
            filter_settings=FilterSettings(stream_text_limit=len(term), preset_ids=[p.id]),
        )
        q = asyncio.Queue()
        c._make_handler(q)(SimpleNamespace(message=term + "abc", user="u"))
        self.assertTrue(q.empty())
        self.assertEqual(c.drop_counts, {"blocked_preset": 1})

    def test_save_button_updates_manual_editor_and_preserves_draft(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
        from lindoma.ui.manual_chat import ManualChat

        app = QApplication.instance() or QApplication([])
        with (
            TemporaryDirectory() as d,
            patch("lindoma.core.message_filters.SETTINGS_PATH", Path(d) / "settings.json"),
        ):
            panel = ChatFilterSettingsPanel()
            chat = ManualChat(Mock())
            panel.test_limit_saved.connect(chat.set_text_limit)
            voice = SimpleNamespace(
                id="local", name="local", language="ru", source="piper", is_local=True
            )
            chat._receive_scan([voice], [])
            chat.input.setText("😀abc")
            panel.stream_limit.setValue(701)
            panel.test_limit.setValue(3)
            panel.save.click()
            self.assertEqual(load_filter_settings().stream_text_limit, 701)
            self.assertEqual(chat.input.text(), "😀abc")
            self.assertFalse(chat.send.isEnabled())
            self.assertIn("4/3", chat.length_label.text())
            with patch.object(chat.job, "start", return_value=False) as submit:
                chat.input.returnPressed.emit()
                submit.assert_not_called()
                chat.input.setText("😀ab")
                self.assertTrue(chat.send.isEnabled())
                chat.send.click()
                self.assertEqual(submit.call_args.args[3], "😀ab")
            restored = ManualChat(Mock())
            self.assertIn("3", restored.input.placeholderText())
            for widget in (panel, chat, restored):
                widget.close()
            app.processEvents()
