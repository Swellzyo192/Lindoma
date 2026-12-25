"""The settings dialog: sections on demand and what each of them changes."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QWidget

from lindoma.core.logger import LOG_FILENAME
from lindoma.core.message_filters import (
    FilterSettings,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.ui.connections_section import ConnectionsSection
from lindoma.ui.diagnostics_section import DiagnosticsSection
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.settings_dialog import SECTIONS, SettingsDialog
from lindoma.ui.simple_mode import SimpleModeWindow
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def dialog() -> Iterator[SettingsDialog]:
    owner = QWidget()
    controller = MagicMock(running=False)
    session = SimpleModeWindow(controller, parent=owner)
    result = SettingsDialog(session, session.show, owner)
    yield result
    result.close()
    session.close()


def _page(dialog: SettingsDialog, row: int) -> QWidget | None:
    page = dialog.pages.widget(row)
    assert isinstance(page, LazyPage)
    return page.widget()


def test_sections_are_built_when_opened(dialog: SettingsDialog) -> None:
    dialog.show()
    QApplication.processEvents()
    assert [_page(dialog, row) is not None for row in range(len(SECTIONS))] == [
        True,
        *[False] * (len(SECTIONS) - 1),
    ]
    for row in range(len(SECTIONS)):
        dialog.section_list.setCurrentRow(row)
        assert _page(dialog, row) is not None


def test_connections_lead_to_the_stream_field(dialog: SettingsDialog) -> None:
    dialog.show()
    dialog.section_list.setCurrentRow(1)
    section = _page(dialog, 1)
    assert isinstance(section, ConnectionsSection)
    section.youtube_button.click()
    assert not dialog.isVisible()
    assert dialog.session._platform_combo.currentData() == "youtube"


def test_twitch_setup_waits_for_the_end_of_the_session(dialog: SettingsDialog) -> None:
    session = dialog.session
    session._set_running(running=True)
    section = ConnectionsSection(session.twitch, session.show_youtube)
    section.twitch_button.click()
    assert "Остановите" in section.message.text()
    assert session.twitch.process is None
    session._set_running(running=False)


def test_filters_are_saved() -> None:
    save_filter_settings(FilterSettings(max_message_age_s=45, swear_words=["старое"]))
    section = FiltersSection()
    assert section.age.value() == 45
    section.cooldown.setValue(3)
    section.links.setCurrentIndex(section.links.findData("skip"))
    section.words.setPlainText("одно\n\n  два  ")
    section.save_button.click()
    saved = load_filter_settings()
    assert (saved.cooldown_seconds, saved.max_message_age_s) == (3, 45)
    assert (saved.link_mode, saved.swear_words) == ("skip", ["одно", "два"])
    assert "Сохранено" in section.status.text()


def test_damaged_settings_file_is_kept() -> None:
    section = FiltersSection()
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    section.save_button.click()
    assert "Не удалось" in section.status.text()
    assert path.read_text(encoding="utf-8") == "{broken"


def test_report_never_replaces_a_file(tmp_path: Path) -> None:
    section = DiagnosticsSection()
    target = tmp_path / "report.jsonl"
    section.export(target)
    assert "Журнал пока пуст" in section.status.text()
    log = current().log_dir / LOG_FILENAME
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("", encoding="utf-8")
    section.export(target)
    assert target.exists()
    assert "Отчёт сохранён" in section.status.text()
    section.export(target)
    assert "Файл уже есть" in section.status.text()
