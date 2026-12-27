"""A user intending to skip a displayed message must never cancel its successor."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from typing_extensions import override

from lindoma.core.runtime import PendingMessage, SimpleModeController
from lindoma.ui.queue_panel import QueuePanel

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from PyQt6.QtWidgets import QWidget

LEFT = Qt.MouseButton.LeftButton


class _MouseAction(Protocol):
    def __call__(
        self, widget: QWidget, button: Qt.MouseButton, /, *, pos: QPoint = ...
    ) -> None: ...


# QTest is a C++ namespace; its PyQt stub lacks staticmethod on these functions.
mouse_press = cast("_MouseAction", QTest.mousePress)
mouse_release = cast("_MouseAction", QTest.mouseRelease)
mouse_click = cast("_MouseAction", QTest.mouseClick)
mouse_double_click = cast("_MouseAction", QTest.mouseDClick)
mouse_move = cast("Callable[[QWidget, QPoint], None]", QTest.mouseMove)
key_press = cast("Callable[[QWidget, Qt.Key], None]", QTest.keyPress)
key_release = cast("Callable[[QWidget, Qt.Key], None]", QTest.keyRelease)


class Controller(SimpleModeController):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[str] = []

    @property
    @override
    def running(self) -> bool:
        return True

    @override
    def skip(self, message_id: str) -> bool:
        self.requests.append(message_id)
        return super().skip(message_id)

    def display(self, mid: str | None) -> None:
        for item in self.pending_messages:
            self._messages.discard(item.message_id)
        if mid:
            self._messages.add(PendingMessage("user", "message", message_id=mid))
            assert self._messages.claim(mid) is not None
        self._messages.playing_id = mid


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
    controller.display(mid)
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
        key_press(button, Qt.Key.Key_Space)
    else:
        mouse_press(button, LEFT)
    show_message(panel, controller, "B")
    if activation == "keyboard":
        key_release(button, Qt.Key.Key_Space)
    else:
        mouse_release(button, LEFT)
    assert controller.requests == ["A"]
    button.click()
    assert controller.requests == ["A", "B"]


def test_drag_out_and_back_does_not_retarget(bound: tuple[QueuePanel, Controller]) -> None:
    panel, controller = bound
    button = panel.skip_btn
    inside = button.rect().center()
    outside = QPoint(-10, -10)
    mouse_press(button, LEFT, pos=inside)
    mouse_move(button, outside)
    assert not button.isDown()
    show_message(panel, controller, "B")
    mouse_move(button, inside)
    assert button.isDown()
    mouse_release(button, LEFT, pos=inside)
    assert controller.requests == ["A"]


def test_release_outside_cancels_then_new_click_uses_new_target(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    mouse_press(button, LEFT)
    mouse_release(button, LEFT, pos=QPoint(-10, -10))
    assert not controller.requests
    show_message(panel, controller, "B")
    mouse_click(button, LEFT)
    assert controller.requests == ["B"]


def test_disabled_mid_press_does_not_cancel_next_message(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    mouse_press(button, LEFT)
    panel.set_controls_enabled(False)
    show_message(panel, controller, "B")
    panel.set_controls_enabled(True)
    mouse_release(button, LEFT)
    assert not controller.requests
    mouse_click(button, LEFT)
    assert controller.requests == ["B"]


def test_no_inflight_and_repeated_click_after_accepted_skip(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    mouse_click(button, LEFT)
    mouse_click(button, LEFT)
    assert controller.requests == ["A"]
    show_message(panel, controller, None)
    assert not button.isEnabled()
    show_message(panel, controller, "B")
    mouse_click(button, LEFT)
    assert controller.requests == ["A", "B"]


def test_rebind_during_press_cannot_cancel_new_controller(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, old = bound
    mouse_press(panel.skip_btn, LEFT)
    replacement = Controller()
    panel.set_controller(replacement)
    show_message(panel, replacement, "B")
    mouse_release(panel.skip_btn, LEFT)
    assert old.requests == replacement.requests == []
    panel.skip_btn.click()
    assert replacement.requests == ["B"]


def test_focus_loss_cancels_old_keyboard_press(bound: tuple[QueuePanel, Controller]) -> None:
    panel, controller = bound
    button = panel.skip_btn
    button.setFocus()
    key_press(button, Qt.Key.Key_Space)
    panel.pause_btn.setFocus()
    QApplication.processEvents()
    show_message(panel, controller, "B")
    key_release(button, Qt.Key.Key_Space)
    assert not controller.requests
    button.click()
    assert controller.requests == ["B"]


def test_backend_changed_before_refresh_never_receives_successor(
    bound: tuple[QueuePanel, Controller],
) -> None:
    panel, controller = bound
    button = panel.skip_btn
    mouse_press(button, LEFT)
    controller.display("B")
    mouse_release(button, LEFT)
    assert controller.requests == ["A"]


def test_double_click_cannot_cancel_successor(bound: tuple[QueuePanel, Controller]) -> None:
    panel, controller = bound
    button = panel.skip_btn
    mouse_click(button, LEFT)
    show_message(panel, controller, "B")
    mouse_double_click(button, LEFT)
    mouse_release(button, LEFT)
    assert controller.requests == ["A"]
    mouse_click(button, LEFT)
    assert controller.requests == ["A", "B"]
