"""Rendering regression: switch themes on open chat, queue, OAuth and toast widgets."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    from PyQt6.QtWidgets import QApplication, QLabel
except ImportError as exc:
    raise unittest.SkipTest("Qt 6 is required") from exc

from lindoma.core.runtime import CURATED_VOICES
from lindoma.ui.queue_panel import QueuePanel
from lindoma.ui.simple_mode import SimpleModeWindow, TwitchSetupDialog
from lindoma.ui.theme import ACCENTS, MODES, Appearance, palette_for, theme_manager
from lindoma.ui.toast import ToastType, ToastWidget


def foreground(label):
    return label.palette().color(label.foregroundRole()).name()


def luminance(color):
    rgb = [int(color[n : n + 2], 16) / 255 for n in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


class ChatAppearanceTests(unittest.TestCase):
    def test_existing_widgets_restyle_without_session_or_control_changes(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self.app = app = QApplication.instance() or QApplication([])
        manager = theme_manager()
        original = manager.active
        self.addCleanup(manager.apply, original)
        ctrl = Mock(running=False)
        ctrl.list_voices.return_value = list(CURATED_VOICES)
        ctrl.voice_tuning.return_value = SimpleNamespace(volume=0.3, speed=1.5)
        with (
            patch("lindoma.core.audio_devices.list_output_devices", return_value=[]),
            patch("lindoma.core.audio_devices.load_output_device", return_value=""),
            patch("lindoma.core.audio_devices.save_output_device"),
            patch(
                "lindoma.core.env.resolve_twitch_env",
                return_value=SimpleNamespace(source="missing"),
            ),
        ):
            simple = SimpleModeWindow(ctrl)
            self.addCleanup(simple.close)
            simple.show()
            simple._platform_combo.setCurrentIndex(1)
            simple._video_id_edit.setText("synthetic-demo")
            simple.select_voice(CURATED_VOICES[1].id)
            simple._volume_slider.setValue(39)
            simple._start_button.click()
            simple._on_status("Нет связи", "error")

        msg = SimpleNamespace(
            message_id="a",
            platform="twitch",
            user="Demo",
            message="Чат",
            is_mod=False,
            is_vip=False,
            is_subscriber=False,
        )
        source = SimpleNamespace(
            running=True,
            paused=True,
            volume=0.39,
            active_message_id="a",
            inflight_message=msg,
            pending_messages=[msg],
            drop_counts={},
            sound_delay_s=None,
        )
        queue = QueuePanel(None, source)
        self.addCleanup(queue.close)
        queue.show()
        card = queue._queue_list.itemWidget(queue._queue_list.item(0))
        badge = card.findChild(QLabel, "queuePlatformBadge")
        dialog = TwitchSetupDialog()
        self.addCleanup(dialog.close)
        dialog.setModal(False)
        dialog.show_code("TESTCODE", "https://www.twitch.tv/activate")
        dialog.show()
        toast = ToastWidget("Внимание", "Тест оформления", ToastType.WARNING, duration=60000)
        self.addCleanup(toast.close)
        toast.show()
        icon = toast.findChild(QLabel, "toastIcon")

        for mode in MODES:
            for accent in ACCENTS:
                choice = Appearance(mode=mode, accent=accent)
                tokens = palette_for(choice)
                with self.subTest(mode=mode, accent=accent):
                    manager.apply(choice)
                    app.processEvents()
                    self.assertEqual(foreground(simple._status_label), tokens.ERROR.lower())
                    self.assertEqual(foreground(queue.status_label), tokens.FG_SECONDARY.lower())
                    self.assertEqual(foreground(badge), tokens.ACCENT.lower())
                    self.assertEqual(foreground(card._status_icon), tokens.SUCCESS.lower())
                    self.assertEqual(foreground(icon), tokens.WARNING.lower())
                    for fg, bg in (
                        (tokens.ERROR, tokens.BG_PRIMARY),
                        (tokens.ACCENT, tokens.LIST_SELECTED),
                        (tokens.SUCCESS, tokens.LIST_SELECTED),
                        (tokens.WARNING, tokens.BG_SECONDARY),
                    ):
                        self.assertGreaterEqual(contrast(fg, bg), 4.5)
                    self.assertEqual(simple._video_id_edit.text(), "synthetic-demo")
                    self.assertEqual(simple._volume_slider.value(), 39)
                    self.assertEqual(simple._selected_voice_id(), CURATED_VOICES[1].id)
                    self.assertTrue(simple._running)
                    self.assertFalse(simple._device_combo.isEnabled())
                    self.assertEqual(queue.pause_btn.text(), "Продолжить")
                    self.assertIs(card, queue._queue_list.itemWidget(queue._queue_list.item(0)))
                    self.assertTrue(card.property("active"))
                    self.assertIn("TESTCODE", dialog._code_label.text())
                    self.assertTrue(dialog._browser_button.isEnabled())
                    self.assertTrue(toast.isVisible())
        # Dynamic properties must change color within a mode as well.
        simple._on_status("Речь", "playing")
        self.assertEqual(foreground(simple._status_label), tokens.SUCCESS.lower())
        dialog.show_error("Остановлено")
        self.assertEqual(foreground(dialog._status_label), tokens.ERROR.lower())
        ctrl.start.assert_called_once()
        ctrl.stop.assert_not_called()
        ctrl.set_voice_tuning.assert_not_called()
