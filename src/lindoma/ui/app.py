"""One real top-level Qt window for both installed and portable Lindoma."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.portable import LindomaPaths
    from lindoma.user_paths import UserDataPaths

from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from lindoma.ui.i18n import configure, tr
from lindoma.ui.main_window import MainWindow


class GuiStartupError(RuntimeError):
    """A missing mandatory GUI dependency; safe to display."""


class LindomaApp(MainWindow):
    def __init__(self, paths: LindomaPaths | None=None, user_paths: UserDataPaths | None=None) -> None:
        from lindoma.portable import DependencyChecker, LindomaPaths
        from lindoma.voices.registry import VoiceRegistry

        resolved = paths if paths is not None else LindomaPaths(user_paths=user_paths)
        profile = user_paths if user_paths is not None else resolved.user_paths
        # Server-only frameworks are checked by --check-deps and imported by
        # --headless, not needed to display the desktop or synthesize speech.
        deps = DependencyChecker(resolved).check_python_packages(only=("PyQt6",))
        missing = [d.name for d in deps if d.status.value == "missing"]
        if missing:
            configure(profile.settings_file)
            raise GuiStartupError(tr("Не хватает обязательных компонентов: {}. Проверьте установку командой --check-deps.",
                                     "Missing required components: {}. Run --check-deps to check the installation.").format(", ".join(missing)))
        profile.ensure_dirs()
        super().__init__(VoiceRegistry(user_paths=profile), settings_path=profile.settings_file)
        self._paths = resolved
        self._user_paths = profile
        icon = QIcon(str(Path(__file__).resolve().parents[1] / "assets" / "lindoma.ico"))
        if not icon.isNull():
            self.setWindowIcon(icon)
            app = QApplication.instance()
            if app is not None:
                app.setWindowIcon(icon)
