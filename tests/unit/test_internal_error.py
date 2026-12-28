"""An unexpected error in the window is reported, and the application goes on."""

from __future__ import annotations

import json
import sys
from threading import Thread, get_ident
from typing import TYPE_CHECKING

import pytest
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox
from stream_session import wait_for

from lindoma.core.logger import LOG_FILENAME, configure_logging, reset_logging
from lindoma.ui.internal_error import ErrorReporter
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def messages(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, int]]]:
    """Install the reporter and collect its messages with the thread that shows them."""
    shown: list[tuple[str, int]] = []

    def critical(_parent: object, _title: str, text: str) -> None:
        shown.append((text, get_ident()))
        QApplication.processEvents()

    monkeypatch.setattr(QMessageBox, "critical", critical)
    monkeypatch.setattr(sys, "excepthook", ErrorReporter().report)
    configure_logging(current())
    yield shown
    reset_logging()


def _shown(messages: list[tuple[str, int]]) -> bool:
    QApplication.processEvents()
    return bool(messages)


def _fail() -> None:
    message = "private text"
    raise ValueError(message)


def test_error_in_a_slot_is_shown_and_logged(messages: list[tuple[str, int]]) -> None:
    QTimer.singleShot(0, _fail)
    assert wait_for(lambda: _shown(messages))
    text = messages[0][0]
    assert "ValueError, test_internal_error.py:" in text
    log = (current().log_dir / LOG_FILENAME).read_text(encoding="utf-8")
    event = json.loads(log.splitlines()[-1])
    assert (event["event"], event["error_type"]) == ("internal_error", "ValueError")
    assert "private text" not in text + log


def test_errors_during_the_message_open_no_other(messages: list[tuple[str, int]]) -> None:
    QTimer.singleShot(0, _fail)
    QTimer.singleShot(0, _fail)
    assert wait_for(lambda: _shown(messages))
    QApplication.processEvents()
    assert len(messages) == 1


def test_error_of_another_thread_is_shown_by_the_window_thread(
    messages: list[tuple[str, int]],
) -> None:
    error = ValueError()
    thread = Thread(target=lambda: sys.excepthook(ValueError, error, None))
    thread.start()
    thread.join()
    assert not messages
    assert wait_for(lambda: _shown(messages))
    assert messages[0][1] == get_ident()
