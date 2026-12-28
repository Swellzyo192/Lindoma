"""Regressions preserved when moving experiments onto the 0.5.4 architecture."""

from __future__ import annotations

import asyncio
import json
from typing import Protocol, cast
from unittest.mock import Mock

import pytest

from lindoma.core import stress
from lindoma.core.settings_store import update_settings
from lindoma.tts.instance import InstanceConfig, TTSInstance
from lindoma.tts.silero_engine import SileroEngine, SileroWorkerError
from lindoma.tts.silero_errors import PHRASE, PROCESS_FAILED
from lindoma.tts.types import InstanceState
from lindoma.ui.pronunciation_section import PronunciationSection
from lindoma.user_paths import current
from lindoma.voices.model import VoiceSource


def test_two_dictionary_editors_do_not_lose_unsaved_work() -> None:
    first = PronunciationSection()
    second = PronunciationSection()
    first.words.setPlainText("замок = з+амок")
    first.save_button.click()
    second.words.setPlainText("кот = к+от")
    second.save_button.click()
    assert second.status.property("role") == "error"
    assert second.words.toPlainText() == "кот = к+от"
    assert stress.load_dictionary() == {"замок": "з+амок"}
    reopened = PronunciationSection()
    reopened.words.setPlainText("кот = к+от")
    reopened.save_button.click()
    assert stress.load_dictionary() == {"кот": "к+от"}


@pytest.mark.parametrize("malformed", [["замок"], {"кот": "к+от", "замок": "ошибка"}])
def test_malformed_dictionary_cannot_be_silently_discarded(malformed: object) -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    original = json.dumps({"accent_dictionary": malformed})
    path.write_text(original, encoding="utf-8")
    section = PronunciationSection()
    assert not section.save_button.isEnabled()
    section.words.setPlainText("кот = к+от")
    section.save()
    assert path.read_text(encoding="utf-8") == original


def test_dictionary_that_changes_to_malformed_during_edit_is_preserved() -> None:
    section = PronunciationSection()
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    original = '{"accent_dictionary": null}'
    path.write_text(original, encoding="utf-8")
    section.words.setPlainText("кот = к+от")
    section.save_button.click()
    assert section.status.property("role") == "error"
    assert path.read_text(encoding="utf-8") == original


def test_oversize_dictionary_is_rejected_before_save() -> None:
    section = PronunciationSection()
    section.words.setPlainText("\n" * (stress.MAX_DICTIONARY_TEXT + 1))
    section.save_button.click()
    assert section.status.property("role") == "error"
    assert not stress.load_dictionary()


def test_non_dictionary_settings_and_successive_saves_are_preserved() -> None:
    section = PronunciationSection()
    path = current().settings_file
    update_settings(path, lambda data: data.update({"unrelated": True}))
    for marked in ("з+амок", "зам+ок"):
        section.words.setPlainText(f"замок = {marked}")
        section.save_button.click()
        assert section.status.property("role") == "success"
        assert stress.load_dictionary() == {"замок": marked}
    assert json.loads(path.read_text(encoding="utf-8"))["unrelated"] is True


class _PhraseInstance(Protocol):
    @property
    def can_speak(self) -> bool: ...

    @property
    def state(self) -> InstanceState: ...

    def get_status(self) -> dict[str, object]: ...

    async def speak(self, text: str) -> bytes: ...


@pytest.mark.parametrize(
    ("source", "voice"),
    [(VoiceSource.SILERO, "silero_ru_baya"), (VoiceSource.SILERO_CIS, "silero_cis_ru_aigul")],
)
def test_rejected_silero_phrase_keeps_the_api_instance_available(
    monkeypatch: pytest.MonkeyPatch, source: VoiceSource, voice: str
) -> None:
    audio = b"\x02\x00"
    speak = Mock(side_effect=[SileroWorkerError(PHRASE), audio, SileroWorkerError(PROCESS_FAILED)])
    monkeypatch.setattr(SileroEngine, "speak", speak)
    instance = cast("_PhraseInstance", TTSInstance(InstanceConfig("local", voice, source)))
    with pytest.raises(SileroWorkerError) as error:
        asyncio.run(instance.speak("проверка"))
    assert error.value.code == PHRASE
    assert instance.get_status()["current_text"] is None
    assert instance.can_speak
    assert instance.state == InstanceState.IDLE
    assert asyncio.run(instance.speak("следующая фраза")) == audio
    with pytest.raises(SileroWorkerError) as error:
        asyncio.run(instance.speak("сбой"))
    assert error.value.code == PROCESS_FAILED
    assert instance.state == InstanceState.ERROR
    assert not instance.can_speak
    assert instance.get_status()["current_text"] is None
