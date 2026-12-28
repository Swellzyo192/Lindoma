"""The settings section that saves a report without chat text or personal data."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QFileDialog, QPushButton, QVBoxLayout, QWidget
from typing_extensions import override

from lindoma.core.diagnostics import export_support_log
from lindoma.core.logger import LOG_FILENAME
from lindoma.ui.cards import label
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state
from lindoma.user_paths import current

if TYPE_CHECKING:
    from PyQt6.QtGui import QHideEvent


class DiagnosticsSection(QWidget):
    """Writes the report where the user chooses; nothing is sent."""

    def __init__(self) -> None:
        super().__init__()
        self._chooser: QFileDialog | None = None
        self.save_button = QPushButton(tr("Сохранить отчёт…", "Save a report…"))
        self.save_button.clicked.connect(self._choose)
        self.status = label("", "muted")
        note = tr(
            "Отчёт содержит последние события из журнала и его резервных частей. "
            "Текста чата, имён, токенов и путей в нём нет. Файл остаётся на этом компьютере.",
            "The report holds recent events from the log and its rotated backups. "
            "It has no chat text, names, tokens or paths. The file stays on this computer.",
        )
        layout = QVBoxLayout(self)
        layout.addWidget(label(note, "muted"))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()

    def _choose(self) -> None:
        if self._chooser is None:
            chooser = QFileDialog(self, tr("Новый отчёт", "New report"))
            chooser.setOption(QFileDialog.Option.DontUseNativeDialog)
            chooser.setOption(QFileDialog.Option.DontConfirmOverwrite)
            chooser.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            chooser.setNameFilter("JSON Lines (*.jsonl)")
            chooser.selectFile("lindoma-diagnostics.jsonl")
            chooser.fileSelected.connect(self._export_selected)
            self._chooser = chooser
        self._chooser.show()
        self._chooser.raise_()
        self._chooser.activateWindow()

    def _export_selected(self, path: str) -> None:
        self.export(Path(path))

    @override
    def hideEvent(self, a0: QHideEvent | None) -> None:
        if self._chooser is not None:
            self._chooser.close()
        super().hideEvent(a0)

    def export(self, destination: Path) -> None:
        try:
            report = export_support_log(current().log_dir / LOG_FILENAME, destination)
        except FileExistsError:
            self._report(
                tr("Файл уже есть. Выберите другое имя.", "The file exists. Choose another name."),
                "error",
            )
        except FileNotFoundError:
            self._report(tr("Журнал пока пуст.", "The log is still empty."), "warning")
        except OSError:
            self._report(
                tr("Не удалось создать файл в этой папке.", "Could not write to this folder."),
                "error",
            )
        else:
            text = tr("Отчёт сохранён, событий: {0}.", "The report is saved, events: {0}.")
            text = text.format(report["records"])
            incomplete = report["records_trimmed"] or report["log_status"] == "partial"
            if incomplete:
                text += " " + tr(
                    "Журнал неполный или ограничен объёмом.", "The log is incomplete or trimmed."
                )
            self._report(text, "warning" if incomplete else "success")

    def _report(self, text: str, role: str) -> None:
        set_style_state(self.status, "role", role)
        self.status.setText(text)
