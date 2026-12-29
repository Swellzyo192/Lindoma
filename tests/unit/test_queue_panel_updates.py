"""QueuePanel changes only the cards that differ between two queue states."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel
from stream_session import wait_for

from lindoma.core.language import use_language
from lindoma.core.message_filters import SKIP_REASONS
from lindoma.core.runtime import PendingMessage
from lindoma.ui.queue_panel import QueueCard, QueuePanel

if TYPE_CHECKING:
    from collections.abc import Iterator


@dataclass
class FakeController:
    """The attributes of SimpleModeController that the panel mirrors."""

    pending_messages: list[PendingMessage] = field(default_factory=list[PendingMessage])
    inflight_message: PendingMessage | None = None
    active_message_id: str | None = None
    paused: bool = False
    running: bool = True
    drop_counts: dict[str, int] = field(default_factory=dict[str, int])
    sound_delay_s: float | None = None
    volume: float = 1.0
    skipped: list[str] = field(default_factory=list[str])

    def skip(self, message_id: str) -> bool:
        self.skipped.append(message_id)
        return True


def make_message(name: str, text: str = "hello") -> PendingMessage:
    return PendingMessage(user=f"user-{name}", message=text, message_id=name)


def make_queue(count: int) -> list[PendingMessage]:
    return [make_message(str(number)) for number in range(count)]


@pytest.fixture
def controller() -> FakeController:
    return FakeController(make_queue(30))


@pytest.fixture
def panel(controller: FakeController) -> Iterator[QueuePanel]:
    app = QApplication.instance() or QApplication([])
    widget = QueuePanel(None, controller)
    timer = widget._controller_timer
    assert timer is not None
    timer.stop()
    widget.resize(360, 400)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()
    widget.deleteLater()


def sync(panel: QueuePanel) -> None:
    panel._sync_from_controller()
    QApplication.processEvents()


def cards(panel: QueuePanel) -> list[QueueCard]:
    rows = panel._queue_list
    widgets = [rows.itemWidget(rows.item(row)) for row in range(rows.count())]
    return [widget for widget in widgets if isinstance(widget, QueueCard)]


def names(panel: QueuePanel) -> list[str]:
    return [card.accessibleName() for card in cards(panel)]


def expected_names(messages: list[PendingMessage]) -> list[str]:
    return [f"{item.platform}, {item.user}: {item.message}" for item in messages]


def test_head_removal_keeps_the_other_cards(panel: QueuePanel, controller: FakeController) -> None:
    before = cards(panel)
    del controller.pending_messages[0]
    sync(panel)
    assert cards(panel) == before[1:]


def test_skip_keeps_the_message_of_the_press(panel: QueuePanel, controller: FakeController) -> None:
    controller.inflight_message = make_message("first")
    sync(panel)
    panel.skip_btn.aimed.emit()
    controller.inflight_message = make_message("second")
    sync(panel)
    panel.skip_btn.clicked.emit()
    assert controller.skipped == ["first"]


@pytest.mark.parametrize("language", ["ru", "en"])
def test_statistics_name_every_reason(
    panel: QueuePanel, controller: FakeController, language: str
) -> None:
    use_language(language)
    english = language == "en"
    assert panel.stats.isHidden()
    controller.sound_delay_s = 0.44
    controller.drop_counts = {"stale": 1, "queue_full": 4, "skipped": 1, "failed": 1}
    controller.drop_counts |= dict.fromkeys(SKIP_REASONS, 2)
    sync(panel)
    total = 1 + 4 + 1 + 1 + 2 * len(SKIP_REASONS)
    if english:
        title = f"Not spoken: {total} ("
        text = f"From message to sound: 0.4 s · {title}the queue is full: 4, "
        queue_reasons = (
            "too old: 1",
            "the queue is full: 4",
            "skipped by hand: 1",
            "speech error: 1",
        )
    else:
        title = f"Не озвучено: {total} ("
        text = f"От сообщения до звука: 0,4 с · {title}очередь переполнена: 4, "
        queue_reasons = (
            "устарели: 1",
            "очередь переполнена: 4",
            "пропущены вручную: 1",
            "ошибка озвучки: 1",
        )
    assert panel.stats.text().startswith(text)
    assert panel.stats.text().endswith(": 2, …)")
    tip = panel.stats.toolTip()
    assert tip.startswith(title)
    assert tip.endswith(")")
    assert "…" not in tip
    assert tip.count(": ") == len(controller.drop_counts) + 1
    for queue_reason in queue_reasons:
        assert queue_reason in tip
    for names in SKIP_REASONS.values():
        assert f"{names[int(english)]}: 2" in tip


def test_tail_append_keeps_the_existing_cards(
    panel: QueuePanel, controller: FakeController
) -> None:
    before = cards(panel)
    controller.pending_messages.append(make_message("new"))
    sync(panel)
    assert cards(panel)[:-1] == before
    assert names(panel) == expected_names(controller.pending_messages)


def test_active_change_updates_cards_in_place(
    panel: QueuePanel, controller: FakeController
) -> None:
    before = cards(panel)
    for active in (0, 1):
        controller.active_message_id = str(active)
        sync(panel)
        assert cards(panel) == before
        assert [row for row, card in enumerate(before) if card.property("active")] == [active]


def test_middle_changes_and_reordering_match_the_queue(
    panel: QueuePanel, controller: FakeController
) -> None:
    before = {card.accessibleName(): card for card in cards(panel)}
    queue = controller.pending_messages
    controller.pending_messages = [queue[5], make_message("new"), *queue[1:5], *queue[8:]]
    sync(panel)
    assert names(panel) == expected_names(controller.pending_messages)
    kept = [card for card in cards(panel) if before.get(card.accessibleName()) is card]
    assert len(kept) >= len(queue[8:])


def test_inflight_message_is_inserted_above_the_kept_cards(
    panel: QueuePanel, controller: FakeController
) -> None:
    before = cards(panel)
    controller.inflight_message = make_message("inflight")
    sync(panel)
    assert cards(panel)[1:] == before
    assert names(panel)[0] == "twitch, user-inflight: hello"


def test_changed_text_under_the_same_id_is_shown(
    panel: QueuePanel, controller: FakeController
) -> None:
    controller.pending_messages[3] = make_message("3", "edited")
    sync(panel)
    assert names(panel) == expected_names(controller.pending_messages)


def test_equal_messages_without_ids_keep_their_count(
    panel: QueuePanel, controller: FakeController
) -> None:
    twin = PendingMessage(user="a", message="same")
    other = PendingMessage(user="b", message="other")
    for queue in ([twin, twin, other], [twin, other], [twin, other, twin, twin], [twin]):
        controller.pending_messages = queue
        sync(panel)
        assert names(panel) == expected_names(queue)


def test_placeholder_and_cards_replace_each_other(
    panel: QueuePanel, controller: FakeController
) -> None:
    rows = panel._queue_list
    for _ in range(2):
        controller.pending_messages = []
        sync(panel)
        assert rows.count() == 1
        assert isinstance(rows.itemWidget(rows.item(0)), QLabel)
        controller.pending_messages = make_queue(2)
        sync(panel)
        assert rows.count() == 2
        assert names(panel) == expected_names(controller.pending_messages)


def test_scroll_position_and_stick_to_bottom(panel: QueuePanel, controller: FakeController) -> None:
    scroll = panel._queue_list.verticalScrollBar()
    assert scroll is not None
    scroll.setValue(5)
    controller.pending_messages.append(make_message("first"))
    sync(panel)
    assert scroll.value() == 5
    scroll.setValue(scroll.maximum())
    controller.pending_messages.append(make_message("second", "long text " * 30))
    sync(panel)
    assert scroll.value() == scroll.maximum()


def test_rows_keep_accessible_text_and_height(
    panel: QueuePanel, controller: FakeController
) -> None:
    del controller.pending_messages[0]
    controller.pending_messages.append(make_message("new", "long text " * 30))
    sync(panel)
    panel.resize(260, 400)
    QApplication.processEvents()
    rows = panel._queue_list
    viewport = rows.viewport()
    assert viewport is not None
    width = viewport.width()
    for row, card in enumerate(cards(panel)):
        item = rows.item(row)
        assert item is not None
        assert item.data(Qt.ItemDataRole.AccessibleTextRole) == card.accessibleName()
        assert item.sizeHint().height() == card.row_height(width)


def test_rows_follow_the_width_of_the_panel(panel: QueuePanel, controller: FakeController) -> None:
    for messages in ([], [make_message("one", "ok")]):
        controller.pending_messages = messages
        panel.resize(700, 400)
        sync(panel)
        panel.resize(360, 400)
        assert wait_for(lambda: _row_fits(panel))


def _row_fits(panel: QueuePanel) -> bool:
    QApplication.processEvents()
    rows = panel._queue_list
    row, viewport = rows.itemWidget(rows.item(0)), rows.viewport()
    return row is not None and viewport is not None and row.width() <= viewport.width()
