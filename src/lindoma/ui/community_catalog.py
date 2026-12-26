"""Desktop-only manager of explicitly chosen sources; all file/network work is off Qt."""

from __future__ import annotations

from pathlib import Path
from threading import Event, Thread

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from lindoma.core import community_voices as cv
from lindoma.ui.catalog_errors import catalog_error
from lindoma.ui.i18n import tr
from lindoma.ui.window_geometry import fit_initial


class _Result(QObject):
    ready = pyqtSignal(object, object, str)


class CommunityDialog(QDialog):
    changed = pyqtSignal(object)

    def __init__(self, root, parent=None):
        super().__init__(parent)
        self.root = cv.directory(root)
        self.setWindowTitle(tr("Свои каталоги и модели", "Custom catalogs and models"))
        fit_initial(self, 640, 660)
        self._stop = Event()
        self._busy = False
        self._close_after_cancel = False
        self.result_signal = _Result(self)
        self.result_signal.ready.connect(self._done)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        txt = QLabel(
            tr(
                "Вставьте ссылку на публичный репозиторий Piper в Hugging Face, JSON-каталог Lindoma или сайт, который объявляет такой каталог. При подключении скачивается только список, не модели.",
                "Paste a public Piper repository on Hugging Face, a Lindoma JSON catalog, or a website that advertises one. Connecting downloads the voice list, not the models.",
            )
        )
        txt.setWordWrap(True)
        lay.addWidget(txt)
        self.url = QLineEdit()
        self.url.setAccessibleName(tr("HTTPS-ссылка на каталог", "HTTPS catalog URL"))
        self.url.setPlaceholderText("https://huggingface.co/rhasspy/piper-voices")
        lay.addWidget(self.url)
        self.add = QPushButton(tr("Подключить каталог", "Connect catalog"))
        self.url.textChanged.connect(lambda _: self._controls())
        self.url.returnPressed.connect(lambda: self.add.click() if self.add.isEnabled() else None)
        self.add.clicked.connect(lambda: self._fetch(self.url.text().strip()))
        lay.addWidget(self.add)
        self.sources = QListWidget()
        self.sources.setAccessibleName(tr("Подключённые источники", "Connected sources"))
        self.sources.setMaximumHeight(110)
        lay.addWidget(self.sources)
        row = QHBoxLayout()
        self.refresh = QPushButton(tr("Обновить выбранный", "Refresh selected"))
        self.remove = QPushButton(tr("Убрать источник", "Remove source"))
        self.refresh.clicked.connect(lambda: self._fetch(self._selected()))
        self.remove.clicked.connect(self._remove)
        for btn in (self.refresh, self.remove):
            row.addWidget(btn)
        lay.addLayout(row)
        self.local = QPushButton(tr("Импортировать файлы Piper…", "Import Piper files…"))
        self.local.setToolTip(
            tr(
                "Выберите один или несколько .onnx; рядом с каждым должен быть .onnx.json",
                "Select one or more .onnx files. Each needs a matching .onnx.json alongside it.",
            )
        )
        self.local.clicked.connect(self._import)
        lay.addWidget(self.local)
        self.kokoro = QPushButton(
            tr("Импортировать Kokoro: модель и голоса…", "Import Kokoro: model and voices…")
        )
        self.styles = QPushButton(
            tr("Добавить голоса к основной модели Kokoro…", "Add voices to the main Kokoro model…")
        )
        self.official = QPushButton(
            tr("Импортировать официальную модель Silero RU…", "Import official Silero RU model…")
        )
        self.kokoro.clicked.connect(lambda: self._kokoro(True))
        self.styles.clicked.connect(lambda: self._kokoro(False))
        self.official.clicked.connect(lambda: self._silero(False))
        for button in (self.kokoro, self.styles, self.official):
            lay.addWidget(button)
        edge = QLabel(
            tr(
                "Edge работает через облако. Выберите голос провайдера в каталоге; локальные файлы не поддерживаются.",
                "Edge uses the cloud. Choose a provider voice in the catalog; local files are not supported.",
            )
        )
        edge.setWordWrap(True)
        lay.addWidget(edge)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        lay.addWidget(self.progress)
        self.message = QLabel(
            tr(
                "Добавляйте только голоса источников, которым доверяете. Учитывайте лицензию каждой модели.",
                "Only add voices from sources you trust. Check the license for each model.",
            )
        )
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.cancel = QPushButton(tr("Отменить операцию", "Cancel operation"))
        self.cancel.clicked.connect(self._stop.set)
        lay.addWidget(self.cancel)
        self.close_btn = QPushButton(tr("Закрыть", "Close"))
        self.close_btn.clicked.connect(self.reject)
        outer.addWidget(self.close_btn)
        self.sources.itemSelectionChanged.connect(self._controls)
        self._reload()

    def _reload(self):
        previous = self._selected()
        rows = list(cv.snapshot(self.root).get("sources", {}))
        self.sources.clear()
        self.sources.addItems(rows)
        if rows:
            self.sources.setCurrentRow(rows.index(previous) if previous in rows else 0)
        self._controls()

    def _selected(self):
        item = self.sources.currentItem()
        return item.text() if item else ""

    def _controls(self):
        for widget in (
            self.add,
            self.local,
            self.url,
            self.sources,
            self.kokoro,
            self.styles,
            self.official,
        ):
            widget.setEnabled(not self._busy)
        for widget in (self.refresh, self.remove):
            widget.setEnabled(not self._busy and bool(self._selected()))
        self.add.setEnabled(not self._busy and bool(self.url.text().strip()))
        self.cancel.setVisible(self._busy)
        self.progress.setVisible(self._busy)

    def _run(self, fn):
        if self._busy:
            return
        self._busy = True
        self._stop.clear()
        self._controls()
        self.message.setText(tr("Выполняется…", "Working…"))
        stop = self._stop
        bridge = self.result_signal

        def check():
            if stop.is_set():
                raise InterruptedError(tr("Операция отменена.", "Operation cancelled."))

        def work():
            ids = []
            err = None
            msg = ""
            try:
                ids, msg = fn(check)
            except Exception as exc:  # worker must always terminate visibly
                # Server status and fixed validation errors are useful; never expose signed URLs.
                err = (
                    catalog_error(str(exc))[:220]
                    if (isinstance(exc, ValueError) and "://" not in str(exc))
                    or str(exc) == "Сначала установите локальную среду Silero"
                    else tr("Операция отменена.", "Operation cancelled.")
                    if isinstance(exc, InterruptedError)
                    else tr(
                        "Не удалось выполнить операцию. Проверьте ссылку, доступ и формат файлов.",
                        "Could not complete the operation. Check the URL, access permissions and file format.",
                    )
                )
            try:
                bridge.ready.emit(ids, err, msg)
            except RuntimeError:
                pass  # application closed

        Thread(target=work, daemon=True, name="Lindoma catalog import").start()

    def _fetch(self, url):
        try:
            cv.url_parts(url)
        except ValueError as exc:
            self.message.setText(catalog_error(str(exc)))
            return
        root = self.root

        def run(check):
            rows = cv.fetch_source(url, check)
            check()
            cv.save_source(root, url, rows)
            return [], tr(
                "Каталог сохранён: {0} голосов. Модели не скачивались.",
                "Catalog saved: {0} voices. No models were downloaded.",
            ).format(len(rows))

        self._run(run)

    def _remove(self):
        url = self._selected()
        if not url:
            return
        try:
            cv.remove_source(self.root, url)
        except (OSError, ValueError, TypeError):
            self.message.setText(
                tr("Не удалось сохранить изменение.", "Could not save this change.")
            )
            return
        self._reload()
        self.changed.emit([])
        self.message.setText(
            tr(
                "Источник убран. Уже установленные голоса сохранены.",
                "Source removed. Installed voices have been kept.",
            )
        )

    def _import(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            tr(
                "Выберите модели Piper с соседним .onnx.json",
                "Select Piper models with matching .onnx.json files",
            ),
            "",
            "Piper (*.onnx)",
        )
        if not paths:
            return
        root = self.root

        def run(check):
            ids, errors = cv.import_models(root, paths, check)
            return ids, tr("Готово: {0}; не добавлено: {1}.", "Added: {0}; not added: {1}.").format(
                len(ids), len(errors)
            ) + ("\n" + "\n".join(map(catalog_error, errors[:3])) if errors else "")

        self._run(run)

    def _kokoro(self, with_model):
        model = None
        if with_model:
            model, _ = QFileDialog.getOpenFileName(
                self, tr("Модель Kokoro ONNX", "Kokoro ONNX model"), "", "ONNX (*.onnx)"
            )
            if not model:
                return
        styles, _ = QFileDialog.getOpenFileNames(
            self,
            tr("Выберите файлы голосов Kokoro", "Select Kokoro voice files"),
            "",
            "Kokoro (*.npz *.bin *.npy)",
        )
        if not styles:
            return
        if len(styles) > 32:
            self.message.setText(
                tr("Выберите не более 32 файлов за раз.", "Select at most 32 files at a time.")
            )
            return

        def run(check):
            from lindoma.tts.custom_kokoro import import_kokoro_pack

            ids = []
            failed = 0
            for path in styles:
                try:
                    check()
                    ids.extend(import_kokoro_pack(model, path, check_cancelled=check))
                except InterruptedError:
                    return ids, tr(
                        "Отменено. Добавлено голосов: {n}.", "Canceled. Voices added: {n}."
                    ).format(n=len(ids))
                except (ValueError, RuntimeError, OSError):
                    failed += 1
            return list(dict.fromkeys(ids)), tr(
                "Добавлено голосов: {n}. Файлов с ошибками: {bad}. Модель и стили должны быть совместимы.",
                "Voices added: {n}. Files with errors: {bad}. The model and styles must be compatible.",
            ).format(n=len(set(ids)), bad=failed)

        self._run(run)

    def _silero(self, custom):
        if custom:
            return  # Untrusted executable packages are disabled.
        from lindoma.user_paths import silero_cache_for

        path, _ = QFileDialog.getOpenFileName(
            self, tr("Локальная модель Silero", "Local Silero model"), "", "Silero (*.pt)"
        )
        if not path:
            return
        root = silero_cache_for()
        prompt = tr(
            "Принимаете лицензию CC BY-NC-SA 4.0 официальной модели Silero RU? Можно выбрать v5_6_ru.pt из прежней сборки. После проверки SHA-256 модель сохраняется для этого пользователя вне Portable; среда устанавливается отдельно.",
            "Accept the official Silero RU model’s CC BY-NC-SA 4.0 license? You can select v5_6_ru.pt from an older build. After SHA-256 verification the model is stored outside Portable for this user; the runtime is installed separately.",
        )
        question = QMessageBox(self)
        question.setTextFormat(Qt.TextFormat.PlainText)
        question.setWindowTitle("Silero")
        question.setText(prompt)
        question.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        question.setDefaultButton(QMessageBox.StandardButton.No)
        if question.exec() != QMessageBox.StandardButton.Yes:
            return

        def run(check):
            from lindoma.tts.silero_assets import import_local_model
            from lindoma.tts.silero_engine import SileroEngine

            import_local_model(root, path, accept_license=True, check_cancelled=check)
            return (["silero_ru_aidar"] if SileroEngine().is_ready() else []), tr(
                "Модель проверена и импортирована. Для озвучки нужна среда Silero.",
                "Model verified and imported. Synthesis requires the Silero runtime.",
            )

        self._run(run)

    def _done(self, ids, err, msg):
        self._busy = False
        self._reload()
        self.message.setText(err or msg)
        self.changed.emit(ids)
        if self._close_after_cancel:
            self._close_after_cancel = False
            super().reject()

    def reject(self):
        if self._busy:
            self._close_after_cancel = True
            self._stop.set()
            self.message.setText(tr("Останавливаем операцию…", "Stopping operation…"))
            return
        super().reject()
