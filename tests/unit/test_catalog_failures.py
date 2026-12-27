"""Failures of the voice catalog: what stays usable and what the user reads."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication, QPushButton

from lindoma.core.model_transport import DownloadError
from lindoma.ui import i18n
from lindoma.ui import voice_catalog as vc
from lindoma.ui.error_text import error_text

if TYPE_CHECKING:
    from pathlib import Path


def _finish_scan() -> None:
    pool = QThreadPool.globalInstance()
    assert pool is not None
    assert pool.waitForDone(5000)
    QApplication.processEvents()


def test_failed_scan_keeps_the_list_and_can_be_repeated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = vc.CatalogVoice("ru_RU-irina-medium", "Irina", "piper", "ru", "female", "medium")
    monkeypatch.setattr(vc.voice_downloader, "ensure_voice_index_copy", Mock())
    monkeypatch.setattr(vc, "build_catalog_entries", Mock(return_value=[entry]))
    scan = Mock(side_effect=[PermissionError("private path"), {entry.id}])
    monkeypatch.setattr(vc, "_installed_entries", scan)
    window = vc.VoiceCatalogWindow(cache_dir=tmp_path)
    window.show()
    [retry] = [
        button for button in window.findChildren(QPushButton) if button.text() == "Повторить"
    ]

    _finish_scan()
    assert window.card_count() == 1
    assert retry.isVisible()
    window._search.setText("irina")
    assert retry.isVisible()

    retry.click()
    _finish_scan()
    assert not retry.isVisible()
    assert entry.is_local
    window.close()


@pytest.mark.parametrize(("system", "text"), [("ru", "нет сети"), ("en", "no network")])
def test_download_reason_follows_the_interface_language(
    monkeypatch: pytest.MonkeyPatch, system: str, text: str
) -> None:
    monkeypatch.setattr(i18n, "system_language", lambda: system)
    assert error_text(DownloadError("нет сети", "no network")) == text
