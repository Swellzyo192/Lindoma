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
from lindoma.ui.settings_search import search_terms
from lindoma.ui.style_state import set_style_state
from lindoma.user_paths import current

if TYPE_CHECKING:
    from PyQt6.QtGui import QHideEvent

    from lindoma.core.latency import Stage, StageTiming
    from lindoma.core.runtime import SimpleModeController


class DiagnosticsSection(QWidget):
    """Writes the report where the user chooses; nothing is sent."""

    def __init__(self, controller: SimpleModeController | None = None) -> None:
        super().__init__()
        self._controller = controller
        self._chooser: QFileDialog | None = None
        self.save_button = QPushButton(tr("Сохранить отчёт…", "Save a report…"))
        self.save_button.clicked.connect(self._choose)
        search_terms(self.save_button, "отчёт журнал логи экспорт logs report export jsonl")
        self.status = label("", "muted")
        note = tr(
            "Отчёт содержит последние события из журнала и его резервных частей. "
            "Текста чата, имён, токенов и путей в нём нет. Файл остаётся на этом компьютере.",
            "The report holds recent events from the log and its rotated backups. "
            "It has no chat text, names, tokens or paths. The file stays on this computer.",
        )
        layout = QVBoxLayout(self)
        if controller is not None:
            self.summary = label("", "muted")
            refresh = QPushButton(tr("Обновить сводку очереди", "Refresh queue summary"))
            refresh.clicked.connect(self.refresh_summary)
            self.summary.setText(
                tr("Сводка текущей или последней сессии.", "Current or last session summary.")
            )
            layout.addWidget(refresh)
            layout.addWidget(self.summary)
        layout.addWidget(label(note, "muted"))
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()

    def refresh_summary(self) -> None:
        controller = self._controller
        if controller is None:
            return
        snapshot = controller.latency_snapshot()
        counts = controller.drop_counts
        rows = [
            tr("Озвучено: {0} · В очереди: {1}", "Spoken: {0} · Pending: {1}").format(
                controller.played, controller.pending_count
            ),
            _drop_summary(counts, snapshot.removed_waiting, snapshot.cancelled_turns),
            tr(
                "Последние 256 наблюдений каждого этапа: медиана / p95, мс (n)",
                "Latest 256 samples per stage: median / p95, ms (n)",
            ),
            *(_timing_row(stage, timing) for stage, timing in snapshot.stages.items()),
        ]
        if not snapshot.stages:
            rows.append(tr("Пока нет замеров.", "No measurements yet."))
        rows.append(
            tr(
                "Первый блок: запись в аудиопоток, не слышимый звук.",
                "First write is audio API submission, not audible onset.",
            )
        )
        self.summary.setText("\n".join(rows))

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
        if self._controller is not None and self._controller.running:
            self._controller.flush_latency_summary()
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


def _drop_summary(counts: dict[str, int], removed: int, cancelled: int) -> str:
    filtered = (
        "filter",
        "cooldown",
        "link",
        "blocked_word",
        "blocked_preset",
        "focus_filtered",
        "no_alphanumeric",
        "replacement_invalid",
        "unreadable",
        "input_length",
        "expanded_length",
        "no_speech",
    )
    return tr(
        "Отфильтровано: {0} · Устарело: {1} · Пропущено: {2} · Переполнение: {3}\n"
        "Отменено текущих (вкл. Skip): {4} · Объединено: {5}\nОчищено: {6} · Ошибки: {7}",
        "Filtered: {0} · Expired: {1} · Skipped: {2} · Overflow: {3}\n"
        "Cancelled turns (incl. Skip): {4} · Grouped: {5}\nCleared: {6} · Failed: {7}",
    ).format(
        sum(counts.get(reason, 0) for reason in filtered),
        counts.get("stale", 0),
        removed + counts.get("skipped", 0),
        counts.get("queue_full", 0),
        cancelled,
        counts.get("duplicate_grouped", 0),
        counts.get("cleared", 0),
        counts.get("failed", 0),
    )


def _timing_row(stage: Stage, timing: StageTiming) -> str:
    titles = {
        "intake": tr("Приём сообщения", "Local intake"),
        "turn_wait": tr("Ожидание своей очереди", "Wait for turn"),
        "voice_load": tr("Подготовка голоса", "Voice preparation"),
        "synthesis": tr("Синтез", "Synthesis"),
        "first_write": tr("Вывод до первого блока", "Playback to first write"),
        "intake_to_write": tr("Приём до первого блока", "Intake to first write"),
        "playback": tr("Завершённое воспроизведение", "Completed playback"),
    }
    return f"{titles[stage]}: {timing.p50_ms:.1f} / {timing.p95_ms:.1f} ({timing.samples})"
