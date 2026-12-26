"""Desktop spoken-history view: bounded, literal, current run only, not a queue."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication, QTabWidget, QWidget
except ImportError:
    QApplication = None


def entry(i):
    return SimpleNamespace(
        message_id=f"sid-{i}",
        completed_at=1_700_000_000 + i,
        platform="twitch",
        user="<viewer>",
        message=f"<b>{i}</b> & 🎤",
    )


class HistoryController:
    def __init__(self):
        self.played_history = []
        self.pending_messages = ["keep"]
        self.active_message_id = "keep"
        self.running = True

    def clear_played_history(self):
        self.played_history.clear()

    def clear(self):
        raise AssertionError("History action must not change playback/queue")


@unittest.skipUnless(QApplication, "Qt Widgets required")
class SpokenHistoryUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from lindoma.ui.spoken_history import SpokenHistory

        self.c = HistoryController()
        self.tabs = QTabWidget()
        self.tabs.addTab(QWidget(), "Stream")
        self.h = SpokenHistory(self.c)
        self.tabs.addTab(self.h, "History")
        self.tabs.resize(420, 400)
        self.tabs.show()
        self.addCleanup(self.tabs.close)
        self.tabs.setCurrentWidget(self.h)
        self.app.processEvents()

    def test_limit_order_literal_text_and_accessibility(self):
        self.c.played_history = [entry(i) for i in range(110)]
        self.h.refresh()
        self.assertEqual(self.h.items.count(), 100)
        self.assertEqual(self.h.items.item(0).data(Qt.ItemDataRole.UserRole), "sid-109")
        self.assertEqual(self.h.items.item(99).data(Qt.ItemDataRole.UserRole), "sid-10")
        self.assertIn("<viewer>\n<b>109</b> & 🎤", self.h.items.item(0).text())
        self.assertEqual(
            self.h.items.item(0).data(Qt.ItemDataRole.AccessibleTextRole),
            self.h.items.item(0).text(),
        )
        self.assertEqual(self.h.items.horizontalScrollBar().maximum(), 0)
        self.assertTrue(self.h.clear.isEnabled())

    def test_clear_is_separate_and_stop_start_does_not_clear(self):
        self.assertTrue(self.h.empty.isVisible())
        self.assertFalse(self.h.clear.isEnabled())
        self.c.played_history = [entry(1)]
        self.h.refresh()
        self.c.running = False
        self.tabs.setCurrentIndex(0)
        self.assertFalse(self.h.poll.isActive())
        self.c.running = True
        self.c.played_history.append(entry(2))
        self.tabs.setCurrentWidget(self.h)
        self.assertTrue(self.h.poll.isActive())
        self.assertEqual(self.h.items.count(), 2)
        self.h.clear.click()
        self.assertEqual(self.h.items.count(), 0)
        self.assertTrue(self.h.empty.isVisible())
        self.assertFalse(self.h.clear.isEnabled())
        self.assertEqual(self.c.pending_messages, ["keep"])
        self.assertEqual(self.c.active_message_id, "keep")

    def test_visible_count_counter_is_localised(self):
        self.c.played_history = [entry(1)]
        with patch("lindoma.ui.i18n._active", "ru"):
            self.h.refresh()
            self.assertEqual(self.h.count.text(), "Записей: 1 из 100")
        self.c.played_history.append(entry(2))
        with patch("lindoma.ui.i18n._active", "en"):
            self.h.refresh()
            self.assertEqual(self.h.count.text(), "Entries: 2 of 100")
