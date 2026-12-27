"""Dialog that adds Piper voices from Hugging Face repositories to the catalog."""

from __future__ import annotations

from collections import Counter
from threading import Event
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, Qt, QThreadPool, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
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

from lindoma.core.community_voices import add_repository, community_voices, remove_repository
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain

if TYPE_CHECKING:
    from pathlib import Path


class _Request(QObject):
    """Outlives the dialog, so that a late answer has a receiver."""

    finished = pyqtSignal(int, str)  # number of voices, error


class CommunityDialog(QDialog):
    """Add a repository or remove one; the voices themselves are installed in the catalog."""

    changed = pyqtSignal()

    def __init__(self, directory: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._directory = directory
        self._stop = Event()
        self.setWindowTitle(tr("Голоса с Hugging Face", "Hugging Face voices"))
        self.setMinimumWidth(320)
        self.resize(440, 400)
        self._build()
        self._show_repositories()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(
            self._text(
                tr(
                    "Вставьте ссылку на репозиторий с голосами Piper. Его голоса появятся "
                    "первыми в каталоге, модели скачиваются оттуда по одной.",
                    "Paste a link to a repository with Piper voices. Its voices appear first "
                    "in the catalog, where each model is downloaded separately.",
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
        self._repositories = QListWidget()
        self._repositories.setAccessibleName(tr("Добавленные репозитории", "Added repositories"))
        self._repositories.itemSelectionChanged.connect(self._sync)
        layout.addWidget(self._repositories, 1)
        self._status = self._text(
            tr(
                "Условия использования голоса задаёт его автор: проверьте лицензию на "
                "странице репозитория.",
                "The author sets the terms of use of a voice: check the licence on the "
                "page of the repository.",
            )
        )
        layout.addWidget(self._status)
        self._remove = QPushButton(tr("Убрать из каталога", "Remove from the catalog"))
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

    def _show_repositories(self) -> None:
        self._repositories.clear()
        counts = Counter(voice.repository for voice in community_voices(self._directory).values())
        for repository, count in counts.items():
            item = QListWidgetItem(
                tr(f"{repository} · голосов: {count}", f"{repository} · voices: {count}")
            )
            item.setData(Qt.ItemDataRole.UserRole, repository)
            self._repositories.addItem(item)
        self._sync()

    def _sync(self) -> None:
        self._remove.setEnabled(bool(self._repositories.selectedItems()))

    def _check_stopped(self) -> None:
        if self._stop.is_set():
            raise InterruptedError(tr("остановлено", "stopped"))

    def _on_add(self) -> None:
        text, directory = self._url.text(), self._directory
        self._add.setEnabled(False)
        self._status.setText(tr("Читаем список голосов…", "Reading the list of voices…"))
        request = _Request()
        request.finished.connect(self._on_added)

        def read() -> None:
            try:
                request.finished.emit(add_repository(text, directory, self._check_stopped), "")
            except (OSError, RuntimeError, ValueError) as exc:
                request.finished.emit(0, error_text(exc))

        pool = QThreadPool.globalInstance()
        if pool is not None:
            pool.start(read)

    def _on_added(self, count: int, error: str) -> None:
        self._add.setEnabled(True)
        if error:
            self._status.setText(tr(f"Не добавлено: {error}", f"Not added: {error}"))
            return
        self._url.clear()
        self._status.setText(
            tr(f"Добавлено в каталог голосов: {count}", f"Voices added to the catalog: {count}")
        )
        self._show_repositories()
        self.changed.emit()

    def _on_remove(self) -> None:
        for item in self._repositories.selectedItems():
            try:
                remove_repository(item.data(Qt.ItemDataRole.UserRole), self._directory)
            except OSError as exc:
                self._status.setText(tr(f"Не убрано: {exc}", f"Not removed: {exc}"))
                return
        self._status.setText(
            tr("Установленные голоса остались в каталоге.", "Installed voices stay in the catalog.")
        )
        self._show_repositories()
        self.changed.emit()

    @override
    def done(self, result: int) -> None:
        self._stop.set()
        super().done(result)
