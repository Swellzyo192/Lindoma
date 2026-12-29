"""The settings dialog: sections on demand and what each of them changes."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel, QPushButton, QWidget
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
from lindoma.ui.settings_dialog import GROUPS, SECTIONS, SettingsDialog, SettingsGroup
from lindoma.ui.settings_sidebar import SettingsSplit
from lindoma.ui.simple_mode import SimpleModeWindow
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path


_mouse_click = cast("Callable[[QWidget, Qt.MouseButton], None]", QTest.mouseClick)
_key = cast("Callable[[QWidget, Qt.Key], None]", QTest.keyClick)


@pytest.fixture
def dialog() -> Iterator[SettingsDialog]:
    owner = QWidget()
    controller = MagicMock(running=False)
    session = SimpleModeWindow(controller, parent=owner)
    result = SettingsDialog(session, session.show, owner)
    yield result
    result.discard_unsaved_changes()
    result.close()
    session.close()


def _page(dialog: SettingsDialog, row: int) -> QWidget | None:
    page = dialog.pages.widget(row)
    assert isinstance(page, LazyPage)
    return page.widget()


def test_sections_are_built_when_opened(dialog: SettingsDialog) -> None:
    dialog.show()
    QApplication.processEvents()
    assert [_page(dialog, row) is not None for row in range(len(GROUPS))] == [
        True,
        *[False] * (len(GROUPS) - 1),
    ]
    for row in range(len(GROUPS)):
        dialog.section_list.setCurrentRow(row)
        group = _page(dialog, row)
        assert isinstance(group, SettingsGroup)
        assert len(group.sections) == len(GROUPS[row][2])
    assert sorted(index for _ru, _en, rows in GROUPS for index in rows) == list(
        range(len(SECTIONS))
    )


def test_about_shows_the_version_and_the_commit(
    dialog: SettingsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_dialog, "build_commit", lambda: "0123456789ab")
    dialog.show()
    dialog.section_list.setCurrentRow(len(GROUPS) - 1)
    page = _page(dialog, len(GROUPS) - 1)
    assert page is not None
    texts = {text.text() for text in page.findChildren(QLabel)}
    assert {f"Lindoma {__version__}", "Сборка 0123456789ab"} <= texts


def test_connections_lead_to_the_stream_field(dialog: SettingsDialog) -> None:
    dialog.show()
    dialog.section_list.setCurrentRow(1)
    section = _page(dialog, 1)
    assert isinstance(section, SettingsGroup)
    connections = section.findChild(ConnectionsSection)
    assert connections is not None
    connections.youtube_button.click()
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


def test_nested_settings_windows_leave_the_owner_interactive(dialog: SettingsDialog) -> None:
    from lindoma.ui.twitch_setup import TwitchSetupDialog

    owner = dialog.parentWidget()
    assert owner is not None
    button = QPushButton("Test", owner)
    button.setCheckable(True)
    owner.show()
    dialog.show()
    account = TwitchSetupDialog(dialog.session.twitch)
    account.show()
    assert QApplication.activeModalWidget() is None
    _mouse_click(button, Qt.MouseButton.LeftButton)
    assert button.isChecked()
    account.close()

    section = DiagnosticsSection()
    section.show()
    section.save_button.click()
    chooser = section.findChild(QFileDialog)
    assert chooser is not None
    assert chooser.isVisible()
    section.save_button.click()
    assert section.findChildren(QFileDialog) == [chooser]
    assert QApplication.activeModalWidget() is None
    _mouse_click(button, Qt.MouseButton.LeftButton)
    assert not button.isChecked()
    section.close()
    assert not chooser.isVisible()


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
    assert "Производительность" in [title for title, _en, _build in SECTIONS]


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


def test_settings_navigation_resizes_without_losing_names(dialog: SettingsDialog) -> None:
    dialog.resize(980, 600)
    dialog.show()
    QApplication.processEvents()
    nav = dialog.section_list
    assert not nav.compact
    dialog.split.toggle.click()
    assert nav.compact
    assert dialog.split.sizes()[0] == 56
    items = [nav.item(i) for i in range(nav.count())]
    for row, item in enumerate(items):
        assert item is not None
        assert item.text() == ""
        assert item.data(Qt.ItemDataRole.AccessibleTextRole) == nav.names[row]
        assert not item.icon().isNull()
    dialog.split.toggle.click()
    dialog.split.moveSplitter(600, 1)
    assert dialog.split.sizes()[0] <= 320
    assert not nav.compact
    dialog.resize(460, 390)
    QApplication.processEvents()
    assert nav.compact
    dialog.resize(980, 600)
    QApplication.processEvents()
    assert not nav.compact
    viewport = nav.viewport()
    assert viewport is not None
    assert nav.fontMetrics().horizontalAdvance(max(nav.names, key=len)) < viewport.width()
    for i in range(len(GROUPS)):
        nav.setCurrentRow(i)
        page = dialog.pages.currentWidget()
        assert isinstance(page, LazyPage)
        bar = page.horizontalScrollBar()
        assert bar is not None
        assert bar.maximum() == 0


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("width", [460, 520])
def test_every_settings_group_fits_a_narrow_window(language: str, width: int) -> None:
    from lindoma.core.language import use_language
    from lindoma.ui.theme import Appearance, theme_manager

    use_language(language)
    manager = theme_manager()
    original = manager.active
    manager.apply(Appearance("dark", "mint"))
    owner = QWidget()
    session = SimpleModeWindow(MagicMock(running=False), parent=owner)
    window = SettingsDialog(session, session.show, owner)
    try:
        window.resize(width, 390)
        window.show()
        for row in range(len(GROUPS)):
            window.section_list.setCurrentRow(row)
            QApplication.processEvents()
            page = window.pages.currentWidget()
            assert isinstance(page, LazyPage)
            assert window.width() == width
            bar = page.horizontalScrollBar()
            assert bar is not None
            assert bar.maximum() == 0, (language, width, row)
    finally:
        window.close()
        manager.apply(original)


def _assert_search(window: SettingsDialog, phrase: str, language: str) -> None:
    field = window.search.field
    results = window.search.results
    field.setFocus()
    field.setText(phrase)
    assert results.isVisible()
    assert results.count() == 1
    result = results.item(0)
    assert result is not None
    assert ("Пауза" if language == "ru" else "Pause") in result.text()
    _key(field, Qt.Key.Key_Down)
    assert results.hasFocus()
    _key(results, Qt.Key.Key_Return)
    assert not field.text()
    assert window.isVisible()
    assert window.split.isVisible()
    section = window.findChild(PerformanceSection)
    assert section is not None
    assert section.pause.hasFocus()
    assert window.section_list.currentRow() == 3
    field.setText("unmatched-unique")
    assert results.count() == 1
    none = results.item(0)
    assert none is not None
    assert none.flags() == Qt.ItemFlag.NoItemFlags
    _key(field, Qt.Key.Key_Escape)
    assert window.isVisible()
    assert window.section_list.currentRow() == 3


@pytest.mark.parametrize(
    ("language", "phrase"), [("ru", "задержка между"), ("en", "delay between")]
)
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("width", [520, 1024])
def test_search_reaches_editable_settings(
    language: str, phrase: str, theme: str, width: int
) -> None:
    from lindoma.core.language import use_language
    from lindoma.ui.theme import Appearance, theme_manager

    use_language(language)
    manager = theme_manager()
    original = manager.active
    manager.apply(Appearance(theme, "mint"))
    owner = QWidget()
    session = SimpleModeWindow(MagicMock(running=False), parent=owner)
    window = SettingsDialog(session, session.show, owner)
    try:
        window.resize(width, 510)
        window.show()
        QApplication.processEvents()
        _assert_search(window, phrase, language)
    finally:
        window.close()
        manager.apply(original)


def test_the_main_tabs_work_with_settings_open() -> None:
    from lindoma.ui.main_window import MainWindow

    owner = MainWindow(MagicMock())
    owner.show()
    _mouse_click(owner.settings_button, Qt.MouseButton.LeftButton)
    window = owner.findChild(SettingsDialog)
    assert window is not None
    assert window.isVisible()
    tabs = owner.tabs.tabBar()
    assert tabs is not None
    tabs.setFocus()
    _key(tabs, Qt.Key.Key_Right)
    assert owner.tabs.currentWidget() is owner.test_page
    assert window.isVisible()
    _mouse_click(owner.settings_button, Qt.MouseButton.LeftButton)
    assert owner.findChildren(SettingsDialog) == [window]
    owner.close()
    assert not window.isVisible()


def test_search_excludes_saved_and_unsaved_user_text(dialog: SettingsDialog) -> None:
    dialog.show()
    dialog.section_list.setCurrentRow(1)
    filters = dialog.findChild(FiltersSection)
    assert filters is not None
    filters.words.setPlainText("fixture-private-value")
    dialog.search.field.setText("fixture-private-value")
    assert not dialog.search._matches
    dialog.search.field.clear()
    assert filters.words.toPlainText() == "fixture-private-value"


def test_unreadable_long_labels_collapse_when_font_changes(dialog: SettingsDialog) -> None:
    dialog.resize(980, 600)
    dialog.show()
    dialog.split.moveSplitter(320, 1)
    names = dialog.section_list
    assert not names.compact
    names.setStyleSheet("QListWidget { font-size: 44px; }")
    QApplication.processEvents()
    assert names.compact
    assert dialog.split.sizes()[0] == 56
    names.setStyleSheet("")
    QApplication.processEvents()
    assert not names.compact


@pytest.mark.parametrize("language", ["ru", "en"])
def test_wide_sidebar_labels_use_available_space(language: str) -> None:
    labels = [ru if language == "ru" else en for ru, en, _ in GROUPS]
    split = SettingsSplit(labels, QWidget())
    font = split.list.font()
    for pixels in range(12, 60):
        font.setPixelSize(pixels)
        metrics = QFontMetrics(font)
        if max(metrics.horizontalAdvance(label) for label in labels) > 200:
            break
    split.list.setFont(font)
    split.resize(980, 600)
    split.show()
    try:
        QApplication.processEvents()
        assert not split.list.compact
        width = split.sizes()[0]
        text_width = max(split.list.fontMetrics().horizontalAdvance(label) for label in labels)
        assert 200 < text_width < width - split.list.iconSize().width()
        assert width <= 320
        split.resize(460, 390)
        QApplication.processEvents()
        assert split.list.compact
        assert split.sizes()[0] == 56
        split.resize(980, 600)
        QApplication.processEvents()
        assert not split.list.compact
        assert split.sizes()[0] == width
    finally:
        split.close()


def test_sidebar_drag_to_compact_keeps_user_choice(dialog: SettingsDialog) -> None:
    dialog.resize(980, 600)
    dialog.show()
    split = dialog.split
    split.moveSplitter(285, 1)
    split.moveSplitter(90, 1)
    assert split.list.compact
    split.list.setStyleSheet("QListWidget { font-size: 16px; }")
    dialog.resize(990, 600)
    QApplication.processEvents()
    assert split.list.compact
    assert split.sizes()[0] == 56
    split.toggle.click()
    assert not split.list.compact
    assert split.sizes()[0] == 285
