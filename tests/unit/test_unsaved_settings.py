"""Unsaved-changes protection in SettingsDialog across all manual-save sections."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtCore import QEventLoop, Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from lindoma.core import author_speech, english_aliases, mention_speech, stress
from lindoma.core.language import language as current_language
from lindoma.core.language import use_language
from lindoma.core.message_filters import load_filter_settings
from lindoma.core.queue_settings import load_queue_settings
from lindoma.core.voice_effect import (
    EffectSettings,
    VoiceModel,
    load_effect_settings,
    save_effect_settings,
)
from lindoma.ui.appearance import AppearanceSection
from lindoma.ui.author_settings import AuthorSettings
from lindoma.ui.effect_section import EffectSection
from lindoma.ui.english_aliases_section import EnglishAliasesSection
from lindoma.ui.filters_section import FiltersSection
from lindoma.ui.main_window import MainWindow
from lindoma.ui.mention_settings import MentionSection
from lindoma.ui.performance_section import PerformanceSection
from lindoma.ui.pronunciation_section import PronunciationSection
from lindoma.ui.settings_dialog import GROUPS, SettingsDialog
from lindoma.ui.simple_mode import SimpleModeWindow
from lindoma.user_paths import current
from lindoma.voices.registry import VoiceRegistry

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


_key = cast("Callable[[QWidget, Qt.Key], None]", QTest.keyClick)


def _open_all_groups(dialog: SettingsDialog) -> None:
    for row in range(len(GROUPS)):
        dialog.section_list.setCurrentRow(row)
        QApplication.processEvents()


def _close_button(dialog: SettingsDialog) -> QPushButton:
    buttons = [
        btn for btn in dialog.findChildren(QPushButton) if btn.text() in ("Закрыть", "Close")
    ]
    assert buttons
    return buttons[-1]


def _audio_button(dialog: SettingsDialog) -> QPushButton:
    buttons = [
        btn
        for btn in dialog.findChildren(QPushButton)
        if btn.text() in ("Настроить вывод звука", "Set up the audio output")
    ]
    assert buttons
    return buttons[0]


@pytest.fixture
def settings_window() -> Iterator[tuple[SettingsDialog, MagicMock]]:
    owner = QWidget()
    controller = MagicMock(running=False)
    session = SimpleModeWindow(controller, parent=owner)
    show_stream = MagicMock()
    dialog = SettingsDialog(session, show_stream, owner)
    yield dialog, show_stream
    dialog.discard_unsaved_changes()
    dialog.close()
    session.close()


def _stub_prompt(
    monkeypatch: pytest.MonkeyPatch,
    dialog: SettingsDialog,
    get_choice: Callable[[], str],
) -> list[list[str]]:
    asked: list[list[str]] = []

    def ask(titles: list[str]) -> str:
        asked.append(titles)
        return get_choice()

    monkeypatch.setattr(dialog, "_ask_unsaved", ask)
    return asked


def test_no_warning_when_unchanged_reverted_saved_or_appearance_changed(
    settings_window: tuple[SettingsDialog, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _show_stream = settings_window
    asked = _stub_prompt(monkeypatch, dialog, lambda: "cancel")

    dialog.show()
    _open_all_groups(dialog)
    assert not dialog.has_unsaved_changes()
    assert dialog.close()
    assert not asked

    # Appearance saves immediately and never triggers the prompt.
    dialog.show()
    dialog.section_list.setCurrentRow(0)
    appearance = dialog.findChild(AppearanceSection)
    assert appearance is not None
    appearance.mode.setCurrentIndex(appearance.mode.findData("light"))
    assert not dialog.has_unsaved_changes()
    assert dialog.close()
    assert not asked

    # Editing and reverting back to the saved value does not trigger the prompt.
    dialog.show()
    filters = dialog.findChild(FiltersSection)
    assert filters is not None
    original = filters.cooldown.value()
    filters.cooldown.setValue(original + 2.0)
    assert dialog.has_unsaved_changes()
    filters.cooldown.setValue(original)
    assert not dialog.has_unsaved_changes()
    assert dialog.close()
    assert not asked

    # Already saved edits do not trigger the prompt.
    dialog.show()
    filters.cooldown.setValue(original + 1.5)
    filters.save_button.click()
    assert not dialog.has_unsaved_changes()
    assert dialog.close()
    assert not asked


def _trigger_close(dialog: SettingsDialog, close_via: str) -> None:
    if close_via == "x":
        dialog.close()
    elif close_via == "esc":
        _key(dialog, Qt.Key.Key_Escape)
    elif close_via == "button":
        _close_button(dialog).click()
    else:
        dialog.section_list.setCurrentRow(2)
        _audio_button(dialog).click()


def _manual_editors(
    dialog: SettingsDialog,
) -> tuple[
    FiltersSection,
    PronunciationSection,
    AuthorSettings,
    MentionSection,
    EnglishAliasesSection,
    EffectSection,
    PerformanceSection,
]:
    filters = dialog.findChild(FiltersSection)
    pron = dialog.findChild(PronunciationSection)
    author = dialog.findChild(AuthorSettings)
    mentions = dialog.findChild(MentionSection)
    aliases = dialog.findChild(EnglishAliasesSection)
    effect = dialog.findChild(EffectSection)
    perf = dialog.findChild(PerformanceSection)
    assert filters is not None
    assert pron is not None
    assert author is not None
    assert mentions is not None
    assert aliases is not None
    assert effect is not None
    assert perf is not None
    return filters, pron, author, mentions, aliases, effect, perf


def _edit_all_sections(dialog: SettingsDialog) -> None:
    filters, pron, author, mentions, aliases, effect, perf = _manual_editors(dialog)
    filters.cooldown.setValue(3.5)
    author.mode.setCurrentIndex(author.mode.findData("always"))
    pron.words.setPlainText("творог = твор+ог")
    mentions.mode.setCurrentIndex(mentions.mode.findData("name"))
    aliases.words.setPlainText("gg = гг")
    effect.port.setValue(9123)
    perf.pause.setValue(1.2)


@pytest.mark.parametrize("close_via", ["x", "esc", "button", "audio_link"])
def test_close_paths_prompt_and_respect_cancel_discard_save(
    settings_window: tuple[SettingsDialog, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    close_via: str,
) -> None:
    dialog, show_stream = settings_window
    choice = "cancel"
    asked = _stub_prompt(monkeypatch, dialog, lambda: choice)
    dialog.show()
    _open_all_groups(dialog)
    perf = dialog.findChild(PerformanceSection)
    assert perf is not None

    # Cancel keeps dialog open and preserves the edit.
    perf.pause.setValue(1.5)
    _trigger_close(dialog, close_via)
    assert asked == [["Производительность"]]
    assert dialog.isVisible()
    assert perf.pause.value() == 1.5
    assert load_queue_settings().pause_s == 0.0
    show_stream.assert_not_called()

    # Discard reverts value and closes cleanly.
    choice = "discard"
    _trigger_close(dialog, close_via)
    assert not dialog.isVisible()
    assert perf.pause.value() == 0.0
    assert not dialog.has_unsaved_changes()
    assert load_queue_settings().pause_s == 0.0
    if close_via == "audio_link":
        assert show_stream.call_count == 1

    # Save persists to disk and closes cleanly.
    dialog.show()
    perf.pause.setValue(2.5)
    choice = "save"
    _trigger_close(dialog, close_via)
    assert not dialog.isVisible()
    assert not dialog.has_unsaved_changes()
    assert load_queue_settings().pause_s == 2.5


def test_every_manual_save_section_and_multiple_sections_together(
    settings_window: tuple[SettingsDialog, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _show_stream = settings_window
    choice = "discard"
    asked = _stub_prompt(monkeypatch, dialog, lambda: choice)

    dialog.show()
    _open_all_groups(dialog)
    filters, pron, author, mentions, aliases, effect, perf = _manual_editors(dialog)

    # Modify all 7 manual-save editors at once, then discard -> all revert.
    _edit_all_sections(dialog)
    assert dialog.close()
    assert asked[-1] == [
        "Фильтры чата",
        "Произношение",
        "Эффект голоса",
        "Производительность",
    ]
    assert not dialog.has_unsaved_changes()
    assert filters.cooldown.value() == load_filter_settings().cooldown_seconds
    assert author.mode.currentData() == "never"
    assert pron.words.toPlainText() == ""
    assert mentions.mode.currentData() == "for"
    assert aliases.words.toPlainText() == ""
    assert effect.port.value() == 8000
    assert perf.pause.value() == 0.0

    # Modify all 7 editors again, then save -> all persist to disk.
    dialog.show()
    _edit_all_sections(dialog)
    choice = "save"
    assert dialog.close()
    assert not dialog.has_unsaved_changes()
    assert load_filter_settings().cooldown_seconds == 3.5
    assert author_speech.load_options().mode == author_speech.AuthorMode.ALWAYS
    assert stress.load_dictionary() == {"творог": "твор+ог"}
    assert mention_speech.load().mode == "name"
    assert english_aliases.load_dictionary() == {"gg": "гг"}
    assert load_effect_settings().port == 9123
    assert load_queue_settings().pause_s == 1.2


def test_validation_and_write_errors_keep_dialog_open(
    settings_window: tuple[SettingsDialog, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _show_stream = settings_window
    _stub_prompt(monkeypatch, dialog, lambda: "save")

    dialog.show()
    _open_all_groups(dialog)
    filters, pron, _author, _mentions, _aliases, effect, perf = _manual_editors(dialog)

    # 1. Validation error in EffectSection keeps dialog open on group 2.
    perf.pause.setValue(1.0)
    effect.enabled.setChecked(True)
    dialog.section_list.setCurrentRow(0)
    assert not dialog.close()
    assert dialog.isVisible()
    assert dialog.section_list.currentRow() == 2
    assert "Выберите модель" in effect.status.text()
    # PerformanceSection was valid and already saved.
    assert load_queue_settings().pause_s == 1.0
    effect.discard_changes()

    # 2. Validation error in PronunciationSection keeps dialog open.
    pron.words.setPlainText("слово без знака")
    assert not dialog.close()
    assert dialog.isVisible()
    assert "Не сохранено" in pron.status.text()
    pron.discard_changes()

    # 3. Write error (OSError) keeps dialog open.
    filters.cooldown.setValue(9.0)
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    assert not dialog.close()
    assert dialog.isVisible()
    assert dialog.section_list.currentRow() == 1
    assert "Не удалось" in filters.status.text()


def test_partial_save_marks_saved_sections_clean_and_preserves_failed_draft(
    settings_window: tuple[SettingsDialog, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _show_stream = settings_window
    choice = "save"
    asked = _stub_prompt(monkeypatch, dialog, lambda: choice)

    dialog.show()
    _open_all_groups(dialog)
    filters, _pron, _author, _mentions, _aliases, effect, perf = _manual_editors(dialog)

    # 3 dirty sections: Filters (valid), Effect (invalid: no model), Performance (valid).
    filters.cooldown.setValue(4.0)
    effect.enabled.setChecked(True)
    perf.pause.setValue(1.5)

    assert not dialog.close()
    assert dialog.isVisible()
    assert dialog.section_list.currentRow() == 2
    assert asked == [["Фильтры чата", "Эффект голоса", "Производительность"]]

    # Valid sections were persisted and are no longer dirty.
    assert load_filter_settings().cooldown_seconds == 4.0
    assert load_queue_settings().pause_s == 1.5
    assert not filters.has_unsaved_changes()
    assert not perf.has_unsaved_changes()

    # Failing section preserved its draft and remains the only dirty section.
    assert effect.enabled.isChecked()
    assert effect.has_unsaved_changes()

    # Next close attempt warns ONLY about the still-dirty section, not the saved ones.
    choice = "cancel"
    assert not dialog.close()
    assert asked[-1] == ["Эффект голоса"]
    assert effect.enabled.isChecked()

    # Reverting the failing section leaves nothing dirty -> closes with zero warnings.
    effect.enabled.setChecked(False)
    assert not dialog.has_unsaved_changes()
    prompts_before = len(asked)
    assert dialog.close()
    assert len(asked) == prompts_before


def test_partial_save_inside_pronunciation_keeps_failed_draft_without_resaving_clean_subeditors(
    settings_window: tuple[SettingsDialog, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog, _show_stream = settings_window
    asked = _stub_prompt(monkeypatch, dialog, lambda: "save")

    dialog.show()
    _open_all_groups(dialog)
    _filters, pron, author, mentions, aliases, _effect, _perf = _manual_editors(dialog)

    # Edit all 4 sub-editors in PronunciationSection; stress dictionary is invalid.
    author.mode.setCurrentIndex(author.mode.findData("always"))
    pron.words.setPlainText("слово без знака")
    mentions.mode.setCurrentIndex(mentions.mode.findData("name"))
    aliases.words.setPlainText("gg = гг")

    assert not dialog.close()
    assert dialog.isVisible()
    assert asked == [["Произношение"]]

    # 3 valid sub-editors saved and are clean; invalid stress draft is preserved.
    assert not author.has_unsaved_changes()
    assert not mentions.has_unsaved_changes()
    assert not aliases.has_unsaved_changes()
    assert author_speech.load_options().mode == author_speech.AuthorMode.ALWAYS
    assert mention_speech.load().mode == "name"
    assert english_aliases.load_dictionary() == {"gg": "гг"}
    assert pron.words.toPlainText() == "слово без знака"
    assert pron.has_unsaved_changes()

    # Fix stress dictionary and save via section button -> closes with no repeated warning.
    pron.words.setPlainText("творог = твор+ог")
    assert pron.save()
    assert not pron.has_unsaved_changes()
    prompts_before = len(asked)
    assert dialog.close()
    assert len(asked) == prompts_before
    assert stress.load_dictionary() == {"творог": "твор+ог"}


def test_main_window_close_guards_unsaved_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    reg = VoiceRegistry(cache_dir=current().cache_dir)
    main = MainWindow(reg)
    main.show()
    main._show_session()
    main._open_settings()
    dialog = main._settings_window
    assert dialog is not None
    _open_all_groups(dialog)
    perf = dialog.findChild(PerformanceSection)
    assert perf is not None
    perf.pause.setValue(3.0)

    choice = "cancel"
    _stub_prompt(monkeypatch, dialog, lambda: choice)

    # Cancel keeps BOTH SettingsDialog and MainWindow open.
    assert not main.close()
    assert main.isVisible()
    assert dialog.isVisible()
    assert load_queue_settings().pause_s == 0.0

    # Save persists settings and closes BOTH windows.
    choice = "save"
    assert main.close()
    assert not main.isVisible()
    assert not dialog.isVisible()
    assert load_queue_settings().pause_s == 3.0


@pytest.mark.parametrize(
    ("language", "expected_title", "expected_buttons"),
    [
        (
            "ru",
            "Несохранённые настройки",
            {"Сохранить", "Отбросить", "Вернуться к редактированию"},
        ),
        (
            "en",
            "Unsaved settings",
            {"Save", "Discard", "Return to editing"},
        ),
    ],
)
def test_real_message_box_localization_and_buttons(
    language: str,
    expected_title: str,
    expected_buttons: set[str],
) -> None:
    previous_language = current_language()
    use_language(language)
    owner = QWidget()
    controller = MagicMock(running=False)
    session = SimpleModeWindow(controller, parent=owner)
    dialog = SettingsDialog(session, session.show, owner)
    try:
        dialog.show()
        dialog.section_list.setCurrentRow(3)
        perf = dialog.findChild(PerformanceSection)
        assert perf is not None
        perf.pause.setValue(1.5)

        seen_title = ""
        seen_buttons: set[str] = set()

        def click_cancel() -> None:
            nonlocal seen_title, seen_buttons
            box = QApplication.activeModalWidget()
            assert isinstance(box, QMessageBox)
            seen_title = box.windowTitle()
            seen_buttons = {btn.text() for btn in box.buttons()}
            cancel = box.escapeButton()
            assert cancel is not None
            cancel.click()

        QTimer.singleShot(0, click_cancel)
        assert not dialog.close()
        assert seen_title == expected_title
        assert seen_buttons == expected_buttons
        assert dialog.isVisible()
    finally:
        dialog.discard_unsaved_changes()
        dialog.close()
        session.close()
        use_language(previous_language)


def test_main_window_close_cancel_stops_retry_timer(monkeypatch: pytest.MonkeyPatch) -> None:
    reg = VoiceRegistry(cache_dir=current().cache_dir)
    main = MainWindow(reg)
    main.show()
    main._show_session()
    main._open_settings()
    dialog = main._settings_window
    assert dialog is not None
    _open_all_groups(dialog)
    perf = dialog.findChild(PerformanceSection)
    assert perf is not None
    perf.pause.setValue(2.5)

    asked = _stub_prompt(monkeypatch, dialog, lambda: "cancel")
    main._close_timer.start()
    assert main._close_timer.isActive()

    assert not main.close()
    assert not main._close_timer.isActive()
    assert len(asked) == 1

    loop = QEventLoop()
    QTimer.singleShot(250, loop.quit)
    loop.exec()
    assert len(asked) == 1
    assert main.isVisible()
    assert dialog.isVisible()

    dialog.discard_unsaved_changes()
    dialog.close()
    main.close()


def test_effect_discard_clears_dirty_after_model_rename() -> None:
    save_effect_settings(
        EffectSettings(enabled=True, port=8765, model_id="m1", model_name="Original")
    )
    section = EffectSection()
    assert not section.has_unsaved_changes()

    section._on_found([VoiceModel("m1", "Renamed on server")], "")
    assert section.has_unsaved_changes()

    section.discard_changes()
    assert not section.has_unsaved_changes()
    assert section.models.currentText() == "Original"


def test_settings_save_includes_rvc_change_arriving_during_prompt(
    settings_window: tuple[SettingsDialog, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialog, _show_stream = settings_window
    dialog.show()
    _open_all_groups(dialog)
    perf = dialog.findChild(PerformanceSection)
    effect = dialog.findChild(EffectSection)
    assert perf is not None
    assert effect is not None
    perf.pause.setValue(4.0)

    def ask_and_mutate(_titles: list[str]) -> str:
        effect._on_found([VoiceModel("rvc-late", "Late Model")], "")
        return "save"

    monkeypatch.setattr(dialog, "_ask_unsaved", ask_and_mutate)
    assert dialog.close()
    assert not dialog.has_unsaved_changes()
    assert load_queue_settings().pause_s == 4.0
    assert load_effect_settings().model_id == "rvc-late"
    assert load_effect_settings().model_name == "Late Model"


def _wait_ms(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _open_dirty_settings_in_main() -> tuple[MainWindow, SettingsDialog]:
    reg = VoiceRegistry(cache_dir=current().cache_dir)
    main = MainWindow(reg)
    main.show()
    main._show_session()
    main._open_settings()
    dialog = main._settings_window
    assert dialog is not None
    _open_all_groups(dialog)
    perf = dialog.findChild(PerformanceSection)
    assert perf is not None
    perf.pause.setValue(3.5)
    return main, dialog


def test_retry_close_waits_for_settings_confirmation_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main, dialog = _open_dirty_settings_in_main()
    prompts = 0
    visible_after_tick = False

    def nested_cancel(_titles: list[str]) -> str:
        nonlocal prompts, visible_after_tick
        prompts += 1
        _wait_ms(150)
        visible_after_tick = main.isVisible()
        return "cancel"

    monkeypatch.setattr(dialog, "_ask_unsaved", nested_cancel)
    main._close_timer.start()
    assert not dialog.close()
    assert prompts == 1
    assert visible_after_tick
    assert not main._close_timer.isActive()
    _wait_ms(150)
    assert prompts == 1
    assert main.isVisible()
    assert dialog.isVisible()
    assert load_queue_settings().pause_s == 0.0
    dialog.discard_unsaved_changes()
    dialog.close()
    main.close()


@pytest.mark.parametrize("choice", ["save", "discard"])
def test_retry_close_completes_after_settings_save_or_discard(
    monkeypatch: pytest.MonkeyPatch,
    choice: str,
) -> None:
    main, dialog = _open_dirty_settings_in_main()
    prompts = 0
    visible_after_tick = False

    def nested_choice(_titles: list[str]) -> str:
        nonlocal prompts, visible_after_tick
        prompts += 1
        _wait_ms(150)
        visible_after_tick = main.isVisible()
        return choice

    monkeypatch.setattr(dialog, "_ask_unsaved", nested_choice)
    main._close_timer.start()
    assert dialog.close()
    assert prompts == 1
    assert visible_after_tick
    assert not dialog.isVisible()
    _wait_ms(150)
    assert not main.isVisible()
    assert load_queue_settings().pause_s == (3.5 if choice == "save" else 0.0)
