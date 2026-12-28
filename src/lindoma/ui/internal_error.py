"""An unexpected error is logged and shown instead of closing the application."""

from __future__ import annotations

import sys
from pathlib import Path
from traceback import extract_tb
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QMessageBox

from lindoma.core.logger import LOG_FILENAME, get_logger
from lindoma.ui.i18n import tr
from lindoma.user_paths import current

if TYPE_CHECKING:
    from types import TracebackType


class ErrorReporter(QObject):
    """Replaces ``sys.excepthook``: with the default one PyQt aborts the process."""

    _failed = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._reported: set[str] = set()
        # The signal brings an error of another thread to the thread of the windows.
        self._failed.connect(self._show)

    def report(
        self, kind: type[BaseException], error: BaseException, trace: TracebackType | None
    ) -> None:
        """Log the type and the place only: the text of an error can quote private data."""
        sys.__excepthook__(kind, error, trace)
        places = [f"{Path(frame.filename).name}:{frame.lineno}" for frame in extract_tb(trace)]
        summary = f"{kind.__name__}, {places[-1]}" if places else kind.__name__
        # A failing timer would repeat its message for ever.
        if summary in self._reported:
            return
        self._reported.add(summary)
        get_logger("ui").log(
            "internal_error", level="error", error_type=kind.__name__, places=places
        )
        self._failed.emit(summary)

    def _show(self, summary: str) -> None:
        text = tr(
            "Внутренняя ошибка: {0}.\n\n"
            "Если что-то перестало отвечать, перезапустите Lindoma. Подробности в журнале:\n{1}",
            "Internal error: {0}.\n\n"
            "If something stopped responding, restart Lindoma. The details are in the log:\n{1}",
        )
        log = current().log_dir / LOG_FILENAME
        QMessageBox.critical(None, "Lindoma", text.format(summary, log))
