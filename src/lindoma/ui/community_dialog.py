"""Dialog that adds Piper voices of the user: from Hugging Face repositories and from files."""

from __future__ import annotations

from collections import Counter
from functools import partial
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, Qt, QThreadPool, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma.core.community_voices import (
    add_repository,
    community_voices,
    import_voice,
    remove_local_voice,
    remove_repository,
)
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtGui import QShowEvent

_REMOVE = Qt.ItemDataRole.UserRole
_REMOVED_TEXT = Qt.ItemDataRole.UserRole + 1


class _Request(QObject):
    """Outlives the dialog, so that a late answer has a receiver."""

    finished = pyqtSignal(int, str)  # number of voices, error


class CommunityDialog(QDialog):
    """Add repositories and own files, or remove them."""

    changed = pyqtSignal()

    def __init__(self, directory: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._directory = directory
        self._stop = Event()
        self.setWindowTitle(tr("Свои голоса", "Your voices"))
        self.setMinimumWidth(320)
        self.resize(440, 400)
        self._build()
        self._show_repositories()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(
            self._text(
                tr(
                    "Вставьте ссылку на репозиторий с голосами Piper: они появятся первыми "
                    "в каталоге, скачать их можно там.",
                    "Paste a link to a repository with Piper voices: they appear first in the "
                    "catalog and are downloaded there.",
                )
            )
        )
        self._url = QLineEdit()
        self._url.setAccessibleName(tr("Ссылка на репозиторий", "Repository link"))
        self._url.setPlaceholderText("https://huggingface.co/rhasspy/piper-voices")
        self._url.setMaxLength(300)
        self._add = QPushButton(tr("Добавить", "Add"))
        self._add.setProperty("role", "accent")
        self._add.clicked.connect(self._on_add)
        row = QHBoxLayout()
        row.addWidget(self._url, 1)
        row.addWidget(self._add)
        layout.addLayout(row)
        layout.addWidget(
            self._text(
                tr(
                    "Или выберите файл .onnx, рядом с которым лежит .onnx.json. "
                    "Lindoma сделает свою копию.",
                    "Or choose an .onnx file with its .onnx.json next to it. "
                    "Lindoma makes its own copy.",
                )
            )
        )
        self._import = QPushButton(tr("Выбрать файлы…", "Choose files…"))
        self._import.setAutoDefault(False)
        self._import.clicked.connect(self._on_import)
        layout.addWidget(self._import, 0, Qt.AlignmentFlag.AlignLeft)
        self._repositories = QListWidget()
        self._repositories.setAccessibleName(tr("Добавленные голоса", "Added voices"))
        self._repositories.itemSelectionChanged.connect(self._sync)
        layout.addWidget(self._repositories, 1)
        self._status = self._text(
            tr(
                "Условия использования голоса задаёт его автор: проверьте лицензию.",
                "The author sets the terms of use of a voice: check the licence.",
            )
        )
        layout.addWidget(self._status)
        self._remove = QPushButton(tr("Убрать", "Remove"))
        self._remove.setAutoDefault(False)
        self._remove.clicked.connect(self._on_remove)
        close = QPushButton(tr("Закрыть", "Close"))
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self._remove)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    @staticmethod
    def _text(text: str) -> QLabel:
        label = plain(QLabel(text))
        label.setWordWrap(True)
        return label

    def _show_status(self, text: str) -> None:
        self._status.setText(text)
        self._fit_height()

    def _fit_height(self) -> None:
        """Qt does not count the lines of wrapped labels in the smallest size of a window."""
        layout = self.layout()
        if layout is not None:
            self.setMinimumHeight(layout.minimumHeightForWidth(self.minimumWidth()))

    def _show_repositories(self) -> None:
        self._repositories.clear()
        voices = community_voices(self._directory).values()
        counts = Counter(voice.repository for voice in voices if not voice.is_local_file)
        for repository, count in counts.items():
            self._add_row(
                tr(f"{repository} · голосов: {count}", f"{repository} · voices: {count}"),
                partial(remove_repository, repository),
                tr(
                    "Установленные голоса остались в каталоге.",
                    "Installed voices stay in the catalog.",
                ),
            )
        for voice in voices:
            if voice.is_local_file:
                self._add_row(
                    tr(f"{voice.name} · из файла", f"{voice.name} · from a file"),
                    partial(remove_local_voice, voice.id),
                    tr(
                        "Копия голоса удалена, исходный файл остался.",
                        "The copy of the voice is deleted, the original file stays.",
                    ),
                )
        self._sync()

    def _add_row(self, text: str, remove: Callable[[Path], None], removed: str) -> None:
        item = QListWidgetItem(text)
        item.setData(_REMOVE, remove)
        item.setData(_REMOVED_TEXT, removed)
        self._repositories.addItem(item)

    def _sync(self) -> None:
        self._remove.setEnabled(bool(self._repositories.selectedItems()))

    def _check_stopped(self) -> None:
        if self._stop.is_set():
            raise InterruptedError(tr("остановлено", "stopped"))

    def _on_add(self) -> None:
        text, directory = self._url.text(), self._directory

        def read() -> tuple[int, str]:
            try:
                return add_repository(text, directory, self._check_stopped), ""
            except (OSError, RuntimeError, ValueError) as exc:
                return 0, error_text(exc)

        self._run(read, tr("Читаем список голосов…", "Reading the list of voices…"))

    def _on_import(self) -> None:
        names, _filter = QFileDialog.getOpenFileNames(
            self, tr("Модели Piper", "Piper models"), "", "Piper (*.onnx)"
        )
        if names:
            self.import_files([Path(name) for name in names])

    def import_files(self, paths: list[Path]) -> None:
        directory = self._directory

        def copy() -> tuple[int, str]:
            errors: list[str] = []
            for path in paths:
                try:
                    import_voice(path, directory, self._check_stopped)
                except (OSError, RuntimeError, ValueError) as exc:
                    errors.append(f"{path.name}: {error_text(exc)}")
            return len(paths) - len(errors), "\n".join(errors)

        self._run(copy, tr("Проверяем и копируем…", "Checking and copying…"))

    def _run(self, work: Callable[[], tuple[int, str]], status: str) -> None:
        self._set_busy(busy=True)
        self._show_status(status)
        request = _Request()
        request.finished.connect(self._on_added)
        pool = QThreadPool.globalInstance()
        if pool is not None:
            pool.start(lambda: request.finished.emit(*work()))

    def _set_busy(self, *, busy: bool) -> None:
        self._add.setEnabled(not busy)
        self._import.setEnabled(not busy)

    def _on_added(self, count: int, error: str) -> None:
        self._set_busy(busy=False)
        added = tr(f"Добавлено в каталог голосов: {count}", f"Voices added to the catalog: {count}")
        failed = tr(f"Не добавлено: {error}", f"Not added: {error}")
        if count and error:
            self._show_status(f"{added}\n{failed}")
        else:
            self._show_status(added if count else failed)
        if not count:
            return
        self._url.clear()
        self._show_repositories()
        self.changed.emit()

    def _on_remove(self) -> None:
        item = self._repositories.currentItem()
        if item is None:
            return
        try:
            item.data(_REMOVE)(self._directory)
        except (OSError, RuntimeError) as exc:
            reason = error_text(exc)
            self._show_status(tr(f"Не убрано: {reason}", f"Not removed: {reason}"))
            return
        self._show_status(item.data(_REMOVED_TEXT))
        self._show_repositories()
        self.changed.emit()

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        self._fit_height()

    @override
    def done(self, result: int) -> None:
        self._stop.set()
        super().done(result)
