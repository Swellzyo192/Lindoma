"""The history page: new messages, plain text, refresh only while it is visible."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from lindoma.core.message_queue import HISTORY_SIZE, PendingMessage
from lindoma.core.runtime import SimpleModeController
from lindoma.ui.history_page import HistoryPage

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def page() -> Iterator[HistoryPage]:
    result = HistoryPage(SimpleModeController())
    yield result
    result.close()


def _add(page: HistoryPage, number: int, text: str = "привет") -> None:
    page._controller._history.add(PendingMessage("viewer", text, message_id=str(number)))


def _lines(page: HistoryPage) -> list[str]:
    return page.messages.toPlainText().splitlines()


def test_new_messages_follow_the_shown_ones(page: HistoryPage) -> None:
    _add(page, 1, "<b>раз</b>\nдва")
    page.show()
    _add(page, 2)
    page.refresh()
    page.refresh()
    first, second = _lines(page)
    assert first.endswith("TWITCH  viewer: <b>раз</b> два")
    assert second.endswith("viewer: привет")


def test_only_the_kept_messages_are_shown(page: HistoryPage) -> None:
    for number in range(HISTORY_SIZE + 5):
        _add(page, number, f"номер {number}")
        page.refresh()
    assert len(_lines(page)) == HISTORY_SIZE
    assert _lines(page)[0].endswith("номер 5")


def test_clear_empties_the_history_and_the_page(page: HistoryPage) -> None:
    _add(page, 1)
    page.show()
    page.clear_button.click()
    assert not page._controller.spoken_history
    assert not _lines(page)
    assert not page.clear_button.isEnabled()


def test_hidden_page_does_not_refresh(page: HistoryPage) -> None:
    assert not page._timer.isActive()
    page.show()
    assert page._timer.isActive()
    page.hide()
    assert not page._timer.isActive()
