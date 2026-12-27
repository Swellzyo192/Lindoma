"""Explicit, local creation of a shareable diagnostic file."""

from __future__ import annotations

from PyQt6.QtCore import pyqtBoundSignal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.user_paths import UserDataPaths
    from lindoma.tts.silero_selfcheck import Result

from pathlib import Path
from threading import Thread
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFileDialog, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget
from lindoma.ui.i18n import tr
from lindoma.user_paths import current


class DiagnosticsPanel(QWidget):
    _finished = pyqtSignal(str, int)
    _check_done = pyqtSignal(object)
    _check_progress = pyqtSignal(int, int)

    def __init__(self, parent: QWidget | None=None, *, paths: UserDataPaths | None=None, embedded: bool=False) -> None:
        super().__init__(parent)
        self._paths = paths
        self._busy = False
        self._file_dialog: QFileDialog | None = None
        layout = QVBoxLayout(self)
        if embedded:
            layout.setContentsMargins(0, 0, 0, 0)
            def card(key: str, title: str) -> QVBoxLayout:
                frame = QFrame()
                frame.setProperty("role", "card")
                frame.setObjectName("settings-card-" + key)
                section = QVBoxLayout(frame)
                section.setContentsMargins(12, 10, 12, 12)
                section.setSpacing(8)
                heading = QLabel(title)
                heading.setProperty("role", "heading")
                heading.setWordWrap(True)
                section.addWidget(heading)
                layout.addWidget(frame)
                return section

            checks_layout = card("checks", tr("Проверки", "Checks"))
            report_layout = card("report", tr("Отчёт", "Report"))
        else:
            heading = QLabel(tr("Диагностика", "Diagnostics"))
            heading.setProperty("role", "heading")
            layout.addWidget(heading)
            checks_layout = report_layout = layout
        info = QLabel(tr("Сохраните отчёт после сбоя. Он содержит сведения о сборке, событиях озвучки и этапах установки из последних журналов. Текст чата, имена, токены, адреса и пути не копируются. Файл остаётся на вашем компьютере.",
                         "Save a report after an issue. It contains build information, speech events and installation stages from recent logs. Chat text, names, tokens, addresses and paths are excluded. The file stays on your computer."))
        info.setWordWrap(True)
        report_layout.addWidget(info)
        self.export = QPushButton(tr("Сохранить диагностический файл…", "Save diagnostic file…"))
        self.export.clicked.connect(self._choose)
        report_layout.addWidget(self.export)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        report_layout.addWidget(self.status)
        from lindoma.ui.preview_controller import preview_controller
        self._channel = preview_controller()
        self._check_owner = object()
        self._check_cancel = None
        hint = QLabel(tr("Тихая проверка Silero v5.6 RU: Байя, 4 заданные фразы на скоростях 1×, 0,94× и 1,35×. Без сети, чата и вывода звука.",
                         "Silent Silero v5.6 RU check: Baya, 4 fixed phrases at 1×, 0.94× and 1.35×. No network, chat or audio playback."))
        hint.setWordWrap(True)
        checks_layout.addWidget(hint)
        self.check_button = QPushButton(tr("Проверить Silero", "Check Silero"))
        self.cancel_check = QPushButton(tr("Отменить проверку", "Cancel check"))
        self.check_status = QLabel("")
        self.check_status.setWordWrap(True)
        for widget in (self.check_button, self.cancel_check, self.check_status):
            checks_layout.addWidget(widget)
        self.check_button.clicked.connect(self._start_check)
        self.cancel_check.clicked.connect(self._cancel_check)
        self._channel.changed.connect(self._sync_check)
        self._check_progress.connect(self._show_progress, Qt.ConnectionType.QueuedConnection)
        self._check_done.connect(self._show_result, Qt.ConnectionType.QueuedConnection)
        self._sync_check()
        if not embedded:
            layout.addStretch()
        self._finished.connect(self._done, Qt.ConnectionType.QueuedConnection)

    def _sync_check(self) -> None:
        busy = self._channel.streaming or self._channel.busy
        self.check_button.setEnabled(not busy and self._check_cancel is None)
        self.check_button.setToolTip(tr("Доступно вне трансляции и предпрослушивания.",
                                        "Available when streaming and previews are idle."))
        self.cancel_check.setVisible(self._check_cancel is not None)
        self.cancel_check.setEnabled(self._check_cancel is not None and not self._check_cancel.is_set())

    def _start_check(self) -> None:
        from lindoma.tts.silero_selfcheck import Result, run_check
        if self._check_cancel is not None:
            return
        channel, owner = self._channel, self._check_owner
        cancel = channel.begin(owner)
        if cancel is None:
            self._sync_check()
            return
        self._check_cancel = cancel
        self._sync_check()
        self._show_progress(0, 0)
        # Releasing the application-wide lease must not depend on widget lifetime.
        self._destroy_check = lambda _obj=None: cancel.set()
        self.destroyed.connect(self._destroy_check)
        def emit(sig: pyqtBoundSignal, *args: object) -> None:
            try:
                sig.emit(*args)
            except RuntimeError:
                pass
        progress, done, released = self._check_progress, self._check_done, channel.released
        paths = self._paths
        def worker() -> None:
            try:
                result = run_check(cancel, paths=paths, progress=lambda *args: emit(progress, *args))
            except Exception:
                result = Result(0, 0, "protocol")
            finally:
                emit(released, owner)
            emit(done, result)
        try:
            Thread(target=worker, daemon=True, name="lindoma-silero-selfcheck").start()
        except RuntimeError:
            channel.finish(owner)
            self._show_result(Result(0, 0, "protocol"))

    def _cancel_check(self) -> None:
        if self._check_cancel is not None:
            self._check_cancel.set()
            self.cancel_check.setEnabled(False)
            self.check_status.setText(tr("Отмена проверки…", "Cancelling check…"))

    def _show_progress(self, passed: int, index: int) -> None:
        if self._check_cancel is not None and not self._check_cancel.is_set():
            self.check_status.setText(tr("Проверка… {0}/4, успешно: {1}.",
                                         "Checking… {0}/4, passed: {1}.").format(index, passed))

    def _show_result(self, result: Result) -> None:
        if hasattr(self, "_destroy_check"):
            self.destroyed.disconnect(self._destroy_check)
            del self._destroy_check
        self._check_cancel = None
        self._sync_check()
        if result.stage == "cancel":
            text = tr("Проверка отменена. Успешно: {0}/4.", "Check cancelled. Passed: {0}/4.")
        elif result.stage == "not_ready":
            text = tr("Не проверено: модель или среда Silero v5.6 RU не установлена. Ничего не скачано.",
                      "Not tested: Silero v5.6 RU model or runtime not installed. Nothing downloaded.")
        elif result.stage == "ok":
            text = tr("PASS: получен непустой звук для {0}/4 фраз. Воспроизведение не проверялось.",
                      "PASS: non-silent audio generated for {0}/4 phrases. Playback was not tested.")
        else:
            text = tr("FAIL: успешно {0}/4; запущено {1}/4. Этап: {2}.",
                      "FAIL: passed {0}/4; attempted {1}/4. Stage: {2}.")
        self.check_status.setText(text.format(result.passed, result.attempted, result.stage))

    def _choose(self) -> None:
        if self._busy or self._file_dialog is not None:
            return
        json_filter = "JSON Lines (*.jsonl)"
        txt_filter = tr("Текст (*.txt)", "Text (*.txt)")
        dialog = QFileDialog(self, tr("Новый файл диагностики", "New diagnostic file"))
        # Native save dialogs can block other application windows.
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
        dialog.setOption(QFileDialog.Option.DontConfirmOverwrite)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setFileMode(QFileDialog.FileMode.AnyFile)
        dialog.setNameFilters([json_filter, txt_filter])
        dialog.selectFile("Lindoma-diagnostics")
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._file_dialog = dialog
        self.export.setEnabled(False)
        dialog.finished.connect(self._file_chosen)
        dialog.show()

    def _file_chosen(self, result: int) -> None:
        dialog, self._file_dialog = self._file_dialog, None
        if dialog is None:
            return
        if result != QFileDialog.DialogCode.Accepted or self._busy:
            self.export.setEnabled(not self._busy)
            return
        files = dialog.selectedFiles()
        if not files:
            self.export.setEnabled(True)
            return
        selected, chosen_filter = files[0], dialog.selectedNameFilter()
        txt_filter = tr("Текст (*.txt)", "Text (*.txt)")
        destination = Path(selected)
        if not destination.suffix:
            destination = destination.with_suffix(".txt" if chosen_filter == txt_filter else ".jsonl")
        paths = self._paths or current()
        self._busy = True
        self.export.setEnabled(False)
        self.status.setText(tr("Собираю отчёт…", "Collecting the report…"))
        def run() -> None:
            count = 0
            try:
                from lindoma.core.diagnostics import export_support_log
                result = export_support_log(paths, destination)
                status, count = result["log_status"], result["records"]
            except FileExistsError:
                status = "exists"
            except Exception:
                status = "error"
            try:
                self._finished.emit(status, count)
            except RuntimeError:
                pass
        Thread(target=run, daemon=True, name="lindoma-diagnostic-export").start()

    def _done(self, status: str, count: int) -> None:
        self._busy = False
        self.export.setEnabled(True)
        text = {
            "exists": tr("Файл уже существует. Выберите новое имя; существующий файл не изменён.", "File already exists. Choose a new name; the existing file was not changed."),
            "error": tr("Не удалось создать файл. Выберите доступную папку и расширение .jsonl или .txt.", "Could not create the file. Choose a writable folder and .jsonl or .txt."),
            "no_logs": tr("Файл сохранён. Локальных журналов пока нет; добавлена информация о сборке.", "File saved. No logs yet; build information was included."),
            "partial": tr("Файл сохранён, но часть журналов недоступна. Событий: {0}.", "File saved; some logs could not be read. Events: {0}."),
        }.get(status, tr("Файл сохранён. Событий: {0}. Ничего не отправлено.", "File saved. Events: {0}. Nothing was sent."))
        self.status.setText(text.format(count))
