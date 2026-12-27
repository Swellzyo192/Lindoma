"""A user intending to skip a displayed message must never cancel its successor."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from lindoma.core.runtime import PendingMessage
from lindoma.ui.queue_panel import QueuePanel

if TYPE_CHECKING:
    from collections.abc import Iterator

LEFT = Qt.MouseButton.LeftButton


@dataclass
class Controller:
    inflight_message: PendingMessage | None = None
    active_message_id: str | None = None
    paused: bool = False
    running: bool = True
    volume: float = 1.0
    sound_delay_s: float | None = None
    pending_messages: list[PendingMessage] = field(default_factory=list)
    drop_counts: dict[str, int] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)

    def skip(self, target: str) -> bool:
        self.requests.append(target)
        return target == self.active_message_id


@pytest.fixture
def bound() -> Iterator[tuple[QueuePanel, Controller]]:
    controller = Controller()
    panel = QueuePanel(None, controller)
    assert panel._controller_timer is not None
    panel._controller_timer.stop()
    panel.resize(390, 340)
    panel.show()
    QApplication.processEvents()
    show_message(panel, controller, "A")
    yield panel, controller
    panel.close()


def show_message(panel: QueuePanel, controller: Controller, mid: str | None) -> None:
    message = PendingMessage("user", "message", message_id=mid) if mid else None
    controller.inflight_message = message
    controller.active_message_id = mid
    controller.pending_messages = [message] if message else []
    panel._sync_from_controller()
    QApplication.processEvents()


@pytest.mark.parametrize("activation", ["mouse", "keyboard"])
def test_message_change_during_button_activation(
    bound: tuple[QueuePanel, Controller], activation: str
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    if activation == "keyboard":
        button.setFocus()
        QTest.keyPress(button, Qt.Key.Key_Space)
    else:
        QTest.mousePress(button, LEFT)
    show_message(panel, controller, "B")
    if activation == "keyboard":
        QTest.keyRelease(button, Qt.Key.Key_Space)
    else:
        QTest.mouseRelease(button, LEFT)
    assert controller.requests == ["A"]
    button.click()
    assert controller.requests == ["A", "B"]


def test_drag_out_and_back_does_not_retarget(bound: tuple[QueuePanel, Controller]) -> None:
    panel, controller = bound
    button = panel.skip_btn
    inside = button.rect().center()
    outside = QPoint(-10, -10)
    QTest.mousePress(button, LEFT, pos=inside)
    QTest.mouseMove(button, outside)
    assert not button.isDown()
    show_message(panel, controller, "B")
    QTest.mouseMove(button, inside)
    assert button.isDown()
    QTest.mouseRelease(button, LEFT, pos=inside)
    assert controller.requests == ["A"]


def test_release_outside_cancels_then_new_click_uses_new_target(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    QTest.mousePress(button, LEFT)
    QTest.mouseRelease(button, LEFT, pos=QPoint(-10, -10))
    assert not controller.requests
    show_message(panel, controller, "B")
    QTest.mouseClick(button, LEFT)
    assert controller.requests == ["B"]


def test_disabled_mid_press_does_not_cancel_next_message(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    QTest.mousePress(button, LEFT)
    panel.set_controls_enabled(False)
    show_message(panel, controller, "B")
    panel.set_controls_enabled(True)
    QTest.mouseRelease(button, LEFT)
    assert not controller.requests
    QTest.mouseClick(button, LEFT)
    assert controller.requests == ["B"]


def test_no_inflight_and_repeated_click_after_accepted_skip(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    QTest.mouseClick(button, LEFT)
    QTest.mouseClick(button, LEFT)
    assert controller.requests == ["A"]
    show_message(panel, controller, None)
    assert not button.isEnabled()
    show_message(panel, controller, "B")
    QTest.mouseClick(button, LEFT)
    assert controller.requests == ["A", "B"]


def test_rebind_during_press_cannot_cancel_new_controller(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, old = bound
    QTest.mousePress(panel.skip_btn, LEFT)
    replacement = Controller()
    panel.set_controller(replacement)
    show_message(panel, replacement, "B")
    QTest.mouseRelease(panel.skip_btn, LEFT)
    assert old.requests == replacement.requests == []
    panel.skip_btn.click()
    assert replacement.requests == ["B"]


def test_focus_loss_cancels_old_keyboard_press(bound: tuple[QueuePanel, Controller]) -> None:
    panel, controller = bound
    button = panel.skip_btn
    button.setFocus()
    QTest.keyPress(button, Qt.Key.Key_Space)
    panel.pause_btn.setFocus()
    QApplication.processEvents()
    show_message(panel, controller, "B")
    QTest.keyRelease(button, Qt.Key.Key_Space)
    assert not controller.requests
    button.click()
    assert controller.requests == ["B"]


def test_backend_changed_before_refresh_never_receives_successor(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    QTest.mousePress(button, LEFT)
    controller.active_message_id = "B"
    QTest.mouseRelease(button, LEFT)
    assert controller.requests == ["A"]
