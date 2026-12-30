"""The settings dialog: sections on demand and what each of them changes."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QLabel, QWidget
from rvc_server import MODEL_ID, RvcServer
from stream_session import wait_for

from lindoma import __version__
from lindoma.core import stress
from lindoma.core.logger import LOG_FILENAME
from lindoma.core.message_filters import (
    FilterSettings,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.queue_settings import QueueSettings, load_queue_settings
from lindoma.core.voice_effect import EffectSettings, load_effect_settings
from lindoma.ui import settings_dialog
from lindoma.ui.connections_section import ConnectionsSection
from lindoma.ui.diagnostics_section import DiagnosticsSection
from lindoma.ui.effect_section import EffectSection
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.performance_section import PerformanceSection
from lindoma.ui.pronunciation_section import PronunciationSection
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


def test_about_shows_the_version_and_the_commit(
    dialog: SettingsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_dialog, "build_commit", lambda: "0123456789ab")
    dialog.show()
    dialog.section_list.setCurrentRow(len(SECTIONS) - 1)
    page = _page(dialog, len(SECTIONS) - 1)
    assert page is not None
    texts = {text.text() for text in page.findChildren(QLabel)}
    assert {f"Lindoma {__version__}", "Сборка 0123456789ab"} <= texts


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


def test_zero_age_means_no_limit() -> None:
    save_filter_settings(FilterSettings(max_message_age_s=0))
    section = FiltersSection()
    assert section.age.text() == "без ограничения"
    section.save_button.click()
    assert load_filter_settings().max_message_age_s == 0


def test_presets_phrase_and_lengths_are_saved() -> None:
    save_filter_settings(FilterSettings(preset_ids=["twitch_insults"]))
    section = FiltersSection()
    assert not section.phrase.isEnabled()
    section.presets["twitch_insults"].click()
    section.presets["youtube_profanity"].click()
    section.word_action.setCurrentIndex(section.word_action.findData("replace"))
    section.phrase.setText("слово скрыто")
    section.stream_length.setValue(120)
    section.test_length.setValue(300)
    section.save_button.click()
    saved = load_filter_settings()
    assert saved.preset_ids == ["youtube_profanity"]
    assert (saved.swear_mode, saved.swear_replacement) == ("replace", "слово скрыто")
    assert (saved.stream_text_limit, saved.test_text_limit) == (120, 300)


def test_unusable_phrase_is_refused_only_when_it_is_used() -> None:
    section = FiltersSection()
    section.words.setPlainText("скрыто")
    section.phrase.setText("")
    section.save_button.click()
    assert "Сохранено" in section.status.text()
    section.word_action.setCurrentIndex(section.word_action.findData("replace"))
    for phrase in ("", "слово скрыто"):
        section.phrase.setText(phrase)
        section.save_button.click()
        assert "фраза замены" in section.status.text()
    assert load_filter_settings().swear_mode == "skip"


def test_too_long_word_is_refused() -> None:
    section = FiltersSection()
    section.words.setPlainText("я" * 101)
    section.save_button.click()
    assert "до 100 символов" in section.status.text()


def test_damaged_settings_file_is_kept() -> None:
    section = FiltersSection()
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    section.save_button.click()
    assert "Не удалось" in section.status.text()
    assert path.read_text(encoding="utf-8") == "{broken"


def test_unreadable_filters_are_reported_and_cannot_be_replaced() -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"filters": {"swear_words": "слово"}}', encoding="utf-8")
    section = FiltersSection()
    assert "settings.json" in section.status.text()
    assert not section.save_button.isEnabled()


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


def test_report_includes_events_before_rotation(tmp_path: Path) -> None:
    section = DiagnosticsSection()
    log = current().log_dir / LOG_FILENAME
    log.parent.mkdir(parents=True, exist_ok=True)
    log.with_suffix(".log.1").write_bytes(b'{"event":"session_started","user":"private-marker"}\n')
    log.write_bytes(b'{"event":"synthesis_failed","error_type":"TimeoutError"}\n')
    target = tmp_path / "report.jsonl"
    section.export(target)
    text = target.read_text(encoding="utf-8")
    assert "событий: 2" in section.status.text()
    assert text.index("session_started") < text.index("synthesis_failed")
    assert "private-marker" not in text


def test_performance_section_saves_the_queue_options() -> None:
    section = PerformanceSection()
    assert (section.pause.value(), section.size_limit.value()) == (0, 100)
    assert section.prepare_ahead.isChecked()
    section.pause.setValue(1.5)
    section.size_limit.setValue(20)
    section.prepare_ahead.setChecked(False)
    section.save_button.click()
    assert load_queue_settings() == QueueSettings(pause_s=1.5, prepare_ahead=False, size=20)
    assert "Сохранено" in section.status.text()
    assert PerformanceSection().size_limit.value() == 20
    assert "Производительность" in [section.names[0] for section in SECTIONS]


def _find_models(section: EffectSection) -> None:
    section.find_button.click()

    def answered() -> bool:
        QApplication.processEvents()
        return section.find_button.isEnabled()

    assert wait_for(answered)


def test_effect_is_set_up_with_a_model_of_the_server() -> None:
    with RvcServer() as server:
        section = EffectSection()
        assert not section.enabled.isChecked()
        section.enabled.setChecked(True)
        section.save_button.click()
        assert section.status.text() == "Выберите модель."
        section.port.setValue(server.port)
        _find_models(section)
        assert section.models.currentText() == "Мой голос"
        section.save_button.click()
        saved = EffectSettings(
            enabled=True, port=server.port, model_id=MODEL_ID, model_name="Мой голос"
        )
        assert load_effect_settings() == saved
        server.models = {"models": []}
        _find_models(section)
        assert "модели на нём не загружены" in section.status.text()
    _find_models(section)
    assert "не отвечает" in section.status.text()
    assert EffectSection().models.currentText() == "Мой голос"
    section.enabled.setChecked(False)
    section.save_button.click()
    assert not load_effect_settings().enabled


def test_stress_dictionary_is_saved() -> None:
    stress.save_dictionary({"замок": "з+амок"})
    section = PronunciationSection()
    assert section.words.toPlainText() == "замок = з+амок"
    section.words.setPlainText("замок = зам+ок\nкот = кот")
    section.save_button.click()
    assert section.status.property("role") == "error"
    assert "Строка 2" in section.status.text()
    assert stress.load_dictionary() == {"замок": "з+амок"}
    section.words.setPlainText("замок = зам+ок")
    section.save_button.click()
    assert section.status.property("role") == "success"
    assert stress.load_dictionary() == {"замок": "зам+ок"}


def test_unreadable_stress_dictionary_is_not_replaced() -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    section = PronunciationSection()
    assert not section.save_button.isEnabled()
    assert section.status.property("role") == "error"
