"""LindomaApp — main application entry point for portable mode.

Integrates MainWindow with portable settings, model manager, and auto-setup.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QDialog, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QWidget, QMessageBox, QProgressBar,
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer
from typing import Optional

from lindoma.ui.main_window import MainWindow
from lindoma.ui.theme import WINUI_STYLESHEET


# ─── Download thread ────────────────────────────────────────────


class DownloadWorker(QThread):
    """Download a model in the background."""
    progress = pyqtSignal(str, float)  # (filename, percent)
    finished = pyqtSignal(str, bool, str)  # (filename, success, message)

    def __init__(self, url: str, dest: Path):
        super().__init__()
        self.url = url
        self.dest = dest
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        tmp = self.dest.with_name(self.dest.name + ".part")
        try:
            import httpx
            total = 0
            downloaded = 0
            with httpx.stream("GET", self.url) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0))
                self.dest.parent.mkdir(parents=True, exist_ok=True)
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes(8192):
                        if self._cancelled:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            pct = downloaded / total * 100
                            self.progress.emit(self.dest.name, pct)
                        else:
                            mb = downloaded / (1024 * 1024)
                            self.progress.emit(self.dest.name, 0)
                            self.progress.emit(f"{mb:.1f} MB", 0)

                if not self._cancelled:
                    tmp.replace(self.dest)
                    self.finished.emit(self.dest.name, True, "Скачано успешно")
                else:
                    tmp.unlink(missing_ok=True)
                    self.finished.emit(self.dest.name, False, "Отменено")
        except Exception as e:
            # delete .part on ANY error; a partial file is never published.
            tmp.unlink(missing_ok=True)
            self.finished.emit(self.dest.name, False, str(e))


# ─── Model Manager Dialog ───────────────────────────────────────


class ModelManagerDialog(QDialog):
    """Settings dialog with model download cards."""

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = paths
        self.setWindowTitle("Lindoma — Управление моделями")
        self.setFixedSize(700, 520)
        self._manager = type('FakeManager', (), {
            'list_models': lambda: [],
            'is_installed': lambda x: False,
        })()
        self._load_models()
        self._setup_ui()

    def _load_models(self):
        """Load models from manifest."""
        from lindoma.portable import ModelManager, ModelType, ModelInfo, register_core_models, CORE_MODELS

        class TempPaths:
            models_dir = self.paths.models_dir
            models_manifest = self.paths.models_dir / "manifest.json"

        self._manager = ModelManager(TempPaths)
        register_core_models(self._manager)
        self._models = self._manager.list_models()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title = QLabel("📦 Модель TTS")
        title.setStyleSheet("font-size: 18px; font-weight: 600; color: #ffffff;")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(QLabel("Скачиваются в models/ портативной версии"))
        header.addStretch()
        layout.addLayout(header)

        # Model list
        for model in self._models:
            card = self._create_model_card(model)
            layout.addWidget(card)

        # Close button
        close_btn = QPushButton("Закрыть")
        close_btn.setObjectName("accent-btn")
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn)

        self.setStyleSheet(WINUI_STYLESHEET)

    def _create_model_card(self, model) -> QWidget:
        """Create a single model download card."""
        from lindoma.portable import ModelType
        from lindoma.portable import ModelType

        card = QMainWindow()
        card.setFixedSize(660, 80)
        card.setStyleSheet("""
            QMainWindow {
                background-color: #2a2a2a;
                border: 1px solid #3a3a3a;
                border-radius: 8px;
            }
        """)

        central = QWidget()
        card.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(16)

        # Status icon
        status_icon = QLabel("⬇" if not self._manager.is_installed(model.id) else "✓")
        status_icon.setStyleSheet("font-size: 22px; color: #808080;")
        if self._manager.is_installed(model.id):
            status_icon.setStyleSheet("font-size: 22px; color: #2ecc71;")
        layout.addWidget(status_icon)

        # Info
        info_layout = QVBoxLayout()
        info_layout.setSpacing(2)

        name_label = QLabel(model.name)
        name_label.setStyleSheet("font-size: 14px; font-weight: 600; color: #ffffff;")
        info_layout.addWidget(name_label)

        size_label = QLabel(f"{model.size_mb:.0f} MB • {model.type.value}")
        size_label.setStyleSheet("font-size: 12px; color: #808080;")
        info_layout.addWidget(size_label)

        # Downloaded path
        if self._manager.is_installed(model.id):
            path_label = QLabel(f"Установлен: {self.paths.models_dir}")
            path_label.setStyleSheet("font-size: 11px; color: #2ecc71;")
            info_layout.addWidget(path_label)

        layout.addLayout(info_layout)
        layout.addStretch()

        # Download button
        btn = QPushButton("Скачать" if not self._manager.is_installed(model.id) else "Установлен")
        btn.setObjectName("accent-btn")
        btn.setFixedWidth(120)
        if self._manager.is_installed(model.id):
            btn.setEnabled(False)
            btn.setStyleSheet("""
                QPushButton {
                    background-color: #2a2a2a;
                    color: #808080;
                    border: 1px solid #3a3a3a;
                    border-radius: 6px;
                    padding: 8px 16px;
                    font-size: 13px;
                }
            """)
        btn.clicked.connect(lambda checked, m=model: self._start_download(m))
        layout.addWidget(btn)

        # Progress bar (hidden by default)
        self.progress = None
        if not self._manager.is_installed(model.id):
            self.progress = QProgressBar()
            self.progress.setRange(0, 100)
            self.progress.setTextVisible(False)
            self.progress.setFixedHeight(4)
            self.progress.setStyleSheet("""
                QProgressBar {
                    background-color: #3a3a3a;
                    border: none;
                    border-radius: 2px;
                }
                QProgressBar::chunk {
                    background-color: #0078d4;
                    border-radius: 2px;
                }
            """)
            layout.addWidget(self.progress)

        return card

    def _start_download(self, model):
        """Start downloading a model in background thread."""
        from lindoma.portable import ModelType

        if model.type == ModelType.KOKORO_MAIN:
            dest = self.paths.models_dir / "kokoro-v1.0.onnx"
        elif model.type == ModelType.KOKORO_VOICES:
            dest = self.paths.models_dir / "voices-v1.0.bin"
        elif model.type == ModelType.PIPER_VOICE:
            dest = self.paths.models_dir / f"{model.filename}.onnx"
        elif model.type == ModelType.PIPER_MODEL:
            dest = self.paths.models_dir / f"{model.filename}.onnx"
        else:
            dest = self.paths.models_dir / model.filename

        self.worker = DownloadWorker(model.url, dest)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

        if self.progress:
            self.progress.setValue(0)

    def _on_progress(self, filename: str, pct: float):
        if self.progress:
            self.progress.setValue(int(pct))

    def _on_finished(self, filename: str, success: bool, message: str):
        if self.progress:
            self.progress.setValue(100 if success else 0)


# ─── LindomaApp ────────────────────────────────────────────────


class LindomaApp(QMainWindow):
    """Lindoma application wrapper for portable mode."""

    def __init__(self, paths=None, user_paths=None):
        super().__init__()
        self.paths = paths
        # G2: the injected user-data paths object (portable or profile). Used for
        # the voice registry so every cache resolves under it.
        self._user_paths = user_paths
        self._main_window = None
        self._setup()

    def _setup(self):
        """Initialize the application."""
        self.setWindowTitle("Lindoma")
        self.resize(960, 700)

        # Create settings dialog
        from lindoma.portable import LindomaPaths
        if self.paths:
            # self.paths is already LindomaPaths (injected from cli --portable);
            # pass the root, not the object, else Path() fails with TypeError.
            self._paths = LindomaPaths(app_root=self.paths.app_root)
        else:
            self._paths = LindomaPaths()

        # Check dependencies
        from lindoma.portable import DependencyChecker
        checker = DependencyChecker(self._paths)
        deps = checker.check_all()

        # Find missing critical deps
        missing = [d for d in deps if d.status.value == "missing" and d.name in ("PyQt6", "fastapi", "uvicorn")]
        if missing:
            self._show_critical_error(missing)
            return

        # Create main window
        from lindoma.voices.registry import VoiceRegistry
        from lindoma.user_paths import UserDataPaths
        self._paths.cache_dir.mkdir(parents=True, exist_ok=True)
        self._paths.config_dir.mkdir(parents=True, exist_ok=True)

        # G2: the registry resolves its cache (and every engine cache) through the
        # injected user-data paths object, so --portable relocates them too.
        up = self._user_paths if self._user_paths is not None else UserDataPaths()
        up.ensure_dirs()
        registry = VoiceRegistry(user_paths=up)
        self._main_window = MainWindow(registry)
        self._main_window.setWindowTitle(f"Lindoma {self._paths.portable}")
        self.setCentralWidget(self._main_window)

        # Add settings button to status bar
        self._main_window.status_bar.showMessage("Готов | Настройки → Управление моделями")

        # Startup animation
        QTimer.singleShot(100, lambda: self._main_window.setWindowOpacity(0.0) or
            (lambda: setattr(self._main_window, '_anim_started', True))())

    def _show_critical_error(self, missing):
        """Show error dialog for missing critical dependencies."""
        names = ", ".join(d.name for d in missing)
        QMessageBox.critical(
            self,
            "Lindoma — Ошибка",
            f"Критические зависимости не найдены:\n\n{names}\n\n"
            f"Установите: pip install {' '.join(d.name for d in missing)}"
        )
