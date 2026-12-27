"""Compact sidebar labels are delayed, cancellable and never take input."""

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QHelpEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QToolTip, QVBoxLayout, QWidget

from lindoma.ui.settings_tooltip import SidebarTooltip


@pytest.fixture
def sidebar():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.move(80, 80)
    layout = QVBoxLayout(window)
    buttons = [QPushButton() for _ in range(2)]
    for index, button in enumerate(buttons):
        button.setToolTip(f"Section {index}")
        button.setAccessibleName(f"Section {index}")
        layout.addWidget(button)
    other = QLabel("Content")
    other.setMinimumHeight(80)
    layout.addWidget(other)
    tip = SidebarTooltip(window, buttons)
    tip.set_compact(True)
    window.show()
    app.processEvents()
    QTest.mouseMove(other, other.rect().center())
    yield window, buttons, other, tip
    tip.cancel()
    window.close()


def hover(button):
    QTest.mouseMove(button, button.rect().center())
    QApplication.processEvents()


def test_delayed_sidebar_label_reentry_and_input_transparency(sidebar):
    window, buttons, other, tip = sidebar
    first, second = buttons
    hover(first)
    QTest.qWait(100)
    assert not tip._popup.isVisible()
    hover(other)
    QTest.qWait(tip.DELAY_MS + 30)
    assert not tip._popup.isVisible()

    hover(first)
    QTest.qWait(tip.DELAY_MS + 60)
    assert tip._popup.isVisible()
    assert tip._label.text() == first.toolTip()
    assert first.accessibleName() == "Section 0"
    flags = tip._popup.windowFlags()
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
    assert flags & Qt.WindowType.WindowTransparentForInput
    assert tip._popup.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert tip._popup.windowModality() == Qt.WindowModality.NonModal
    assert QApplication.activeModalWidget() is None
    bounds = first.screen().availableGeometry()
    assert bounds.contains(tip._popup.frameGeometry())

    hover(second)
    assert not tip._popup.isVisible()
    QTest.qWait(100)
    assert not tip._popup.isVisible()
    QTest.qWait(tip.DELAY_MS)
    assert tip._popup.isVisible()
    assert tip._label.text() == second.toolTip()
    clicks = []
    second.clicked.connect(lambda: clicks.append(True))
    QTest.mouseClick(second, Qt.MouseButton.LeftButton)
    assert clicks == [True]
    assert not tip._popup.isVisible()
    QTest.qWait(tip.DELAY_MS + 20)
    assert not tip._popup.isVisible()
    hover(other)
    hover(second)
    QTest.qWait(tip.DELAY_MS + 60)
    assert tip._popup.isVisible()


def test_tip_cancels_on_resize_compact_switch_native_event_and_close(sidebar):
    window, buttons, other, tip = sidebar
    first = buttons[0]
    hover(first)
    assert tip._timer.isActive()
    # Native tooltip requests must be consumed; no competing bubble.
    event = QHelpEvent(QEvent.Type.ToolTip, QPoint(5, 5), first.mapToGlobal(QPoint(5, 5)))
    QApplication.sendEvent(first, event)
    assert not QToolTip.isVisible()
    assert not tip._popup.isVisible()
    window.resize(window.width() + 20, window.height() + 20)
    QApplication.processEvents()
    QTest.qWait(tip.DELAY_MS + 30)
    assert not tip._popup.isVisible()

    hover(other)
    hover(first)
    QTest.qWait(tip.DELAY_MS + 60)
    assert tip._popup.isVisible()
    tip.set_compact(False)
    assert not tip._popup.isVisible()
    hover(other)
    hover(first)
    QTest.qWait(tip.DELAY_MS + 30)
    assert not tip._popup.isVisible()
    tip.set_compact(True)
    hover(other)
    hover(first)
    assert tip._timer.isActive()
    window.close()
    QTest.qWait(tip.DELAY_MS + 30)
    assert not tip._popup.isVisible()
