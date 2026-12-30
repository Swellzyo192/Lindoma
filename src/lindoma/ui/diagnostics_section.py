"""The settings section that saves a report without chat text or personal data."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import QFileDialog, QPushButton, QVBoxLayout, QWidget

from lindoma.core.diagnostics import export_diagnostics
from lindoma.core.logger import LOG_FILENAME
from lindoma.ui.cards import label
from lindoma.ui.i18n import tr
from lindoma.ui.style_state import set_style_state
from lindoma.user_paths import current

DIAGNOSTIC_TITLES: dict[str, tuple[str, str]] = {
    "save_button": ("Сохранить отчёт…", "Save a report…"),
}


class DiagnosticsSection(QWidget):
    """Writes the report where the user chooses; nothing is sent."""

    def __init__(self) -> None:
        super().__init__()
        self.save_button = QPushButton(tr(*DIAGNOSTIC_TITLES["save_button"]))
        self.save_button.clicked.connect(self._choose)
        self.status = label("", "muted")
        note = tr(
            "Отчёт содержит события озвучки из журнала. Текста чата, имён, токенов "
            "и путей в нём нет. Файл остаётся на этом компьютере.",
            "The report holds speech events from the log. It has no chat text, names, "
            "tokens or paths. The file stays on this computer.",
        )
        layout = QVBoxLayout(self)
        layout.addWidget(label(note, "muted"))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()

    def _choose(self) -> None:
        chosen, _filter = QFileDialog.getSaveFileName(
            self,
            tr("Новый отчёт", "New report"),
            "lindoma-diagnostics.jsonl",
            "JSON Lines (*.jsonl)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if chosen:
            self.export(Path(chosen))

    def export(self, destination: Path) -> None:
        try:
            count = export_diagnostics(current().log_dir / LOG_FILENAME, destination)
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
            self._report(text.format(count), "success")

    def _report(self, text: str, role: str) -> None:
        set_style_state(self.status, "role", role)
        self.status.setText(text)
