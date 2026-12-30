"""A new desktop profile chooses the chat profanity presets once."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox

from lindoma.core.message_filters import MessageFilter, load_filter_settings
from lindoma.portable import LindomaPaths
from lindoma.ui import i18n
from lindoma.ui.app import GuiStartupError, LindomaApp
from lindoma.user_paths import current

Button = QMessageBox.StandardButton


def _app() -> LindomaApp:
    return LindomaApp(paths=LindomaPaths(user_paths=current()))


@pytest.mark.parametrize(("answer", "blocked"), [(Button.Yes, True), (Button.No, False)])
def test_first_start_persists_only_profanity(
    answer: Button, monkeypatch: pytest.MonkeyPatch, *, blocked: bool
) -> None:
    question = Mock(return_value=answer)
    monkeypatch.setattr(QMessageBox, "question", question)
    assert _app().confirm_first_start()
    assert _app().confirm_first_start()
    question.assert_called_once()
    path = current().settings_file
    settings = load_filter_settings(path)
    assert settings.preset_ids == (["twitch_profanity", "youtube_profanity"] if blocked else [])
    for platform in ("twitch", "youtube"):
        filt = MessageFilter(path=path, platform=platform)
        assert (filt.check("viewer", "what the fuck").action == "skip") is blocked


@pytest.mark.parametrize(
    "old", [b"{}", b"", b"{invalid", b'{"custom": 9}', b'{"filters":{"preset_ids":[]}}']
)
def test_first_start_skips_existing_profile(old: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(old)
    question = Mock(side_effect=AssertionError("existing profile"))
    monkeypatch.setattr(QMessageBox, "question", question)
    assert _app().confirm_first_start()
    assert path.read_bytes() == old
    question.assert_not_called()


def test_cancel_leaves_choice_for_next_start(monkeypatch: pytest.MonkeyPatch) -> None:
    question = Mock(side_effect=[Button.Cancel, Button.Yes])
    monkeypatch.setattr(QMessageBox, "question", question)
    assert not _app().confirm_first_start()
    assert not current().settings_file.exists()
    assert _app().confirm_first_start()
    assert question.call_count == 2


def test_another_instance_saved_while_question_was_open(monkeypatch: pytest.MonkeyPatch) -> None:
    path = current().settings_file

    def choose(*_args: object) -> Button:
        path.write_bytes(b'{ "filters": { "preset_ids": ["youtube_insults"] } }')
        return Button.Yes

    monkeypatch.setattr(QMessageBox, "question", choose)
    with pytest.raises(GuiStartupError):
        _app().confirm_first_start()
    assert path.read_bytes() == b'{ "filters": { "preset_ids": ["youtube_insults"] } }'


def test_unwritable_choice_does_not_start_or_mark_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    from lindoma.core import settings_store

    monkeypatch.setattr(QMessageBox, "question", Mock(return_value=Button.Yes))
    monkeypatch.setattr(settings_store.os, "replace", Mock(side_effect=PermissionError))
    with pytest.raises(GuiStartupError, match="не сохран"):
        _app().confirm_first_start()
    assert not current().settings_file.exists()


@pytest.mark.parametrize(("lang", "text"), [("ru", "Блокировать мат"), ("en", "Block profanity")])
def test_close_localized_first_start_question(
    lang: str, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(i18n, "system_language", lambda: lang)
    window = _app()
    shown: list[str] = []

    def dismiss() -> None:
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            shown.append(box.text())
            box.close()

    QTimer.singleShot(0, dismiss)
    assert not window.confirm_first_start()
    assert len(shown) == 1
    assert text in shown[0]
    assert not current().settings_file.exists()
