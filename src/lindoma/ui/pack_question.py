"""The question before a voice package is installed."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QFileDialog, QMessageBox

from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget

    from lindoma.ui.voice_packs import Install, VoicePack


def ask_install(parent: QWidget, pack: VoicePack) -> Install | None:
    """Ask for the consent; return how to install the package, None when refused."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(tr(*pack.question_title))
    box.setText(tr(*pack.question))
    yes = box.addButton(QMessageBox.StandardButton.Yes)
    box.setDefaultButton(box.addButton(QMessageBox.StandardButton.No))
    from_folder = None
    if pack.install_from is not None:
        box.setInformativeText(
            tr(
                "Без интернета: «Из папки…» — файлы, скачанные на другом компьютере. "
                "Как их скачать, описано в docs/silero.md.",
                'Without internet: "From a folder…" takes files downloaded on another computer. '
                "docs/silero.md describes how to download them.",
            )
        )
        from_folder = box.addButton(
            tr("Из папки…", "From a folder…"), QMessageBox.ButtonRole.AcceptRole
        )
    box.exec()
    if box.clickedButton() is yes:
        return pack.install
    if pack.install_from is None or box.clickedButton() is not from_folder:
        return None
    folder = QFileDialog.getExistingDirectory(
        parent, tr("Папка с файлами Silero", "Folder with the Silero files")
    )
    return partial(pack.install_from, Path(folder)) if folder else None
