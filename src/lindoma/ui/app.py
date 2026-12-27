"""One real top-level Qt window for both installed and portable Lindoma."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from lindoma.ui.i18n import tr
from lindoma.ui.main_window import MainWindow


class GuiStartupError(RuntimeError):
    """A missing mandatory GUI dependency; safe to display."""


class LindomaApp(MainWindow):
    def __init__(self, paths=None, user_paths=None):
        from lindoma.portable import DependencyChecker, LindomaPaths
        from lindoma.voices.registry import VoiceRegistry

        resolved = paths if paths is not None else LindomaPaths(user_paths=user_paths)
        deps = DependencyChecker(resolved).check_python_packages(
            only=("PyQt6", "fastapi", "uvicorn")
        )
        missing = [d.name for d in deps if d.status.value == "missing"]
        if missing:
            text = tr(
                "Не хватает обязательных компонентов: {0}. "
                "Проверьте установку командой --check-deps.",
                "Required components are missing: {0}. Check the installation with --check-deps.",
            )
            raise GuiStartupError(text.format(", ".join(missing)))
        profile = user_paths if user_paths is not None else resolved.user_paths
        profile.ensure_dirs()
        super().__init__(
            VoiceRegistry(user_paths=profile), settings_path=cast("Path", profile.settings_file)
        )
        self._paths = resolved
        self._user_paths = profile
        icon = QIcon(str(Path(__file__).resolve().parents[1] / "assets" / "lindoma.ico"))
        if not icon.isNull():
            self.setWindowIcon(icon)
            app = QApplication.instance()
            if app is not None:
                app.setWindowIcon(icon)
