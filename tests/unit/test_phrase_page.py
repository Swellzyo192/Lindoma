"""The test chat: the same speech as in the stream, without a chat."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication
from stream_session import SILERO_VOICE, VOICE, Engine, Speakers, wait_for

from lindoma.core import audio_devices
from lindoma.core.message_filters import FilterSettings, save_filter_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.voice_options import VoiceOption
from lindoma.ui.phrase_page import PhrasePage
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.simple_mode import SimpleModeWindow

if TYPE_CHECKING:
    from collections.abc import Iterator

OPTIONS = [
    VoiceOption(VOICE, "Ирина (Piper, RU, локально)", "piper"),
    VoiceOption(SILERO_VOICE, "Baya (Silero, RU, локально)", "silero"),
]


@pytest.fixture
def engine() -> Engine:
    return Engine()


@pytest.fixture
def speakers(monkeypatch: pytest.MonkeyPatch) -> Speakers:
    return Speakers(monkeypatch)


@pytest.fixture
def page(
    engine: Engine, speakers: Speakers, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PhrasePage]:
    del speakers
    controller = SimpleModeController(engines={"piper": engine, "silero": engine})
    monkeypatch.setattr(controller, "list_voices", lambda: OPTIONS)
    monkeypatch.setattr(audio_devices, "list_output_devices", list)
    session = SimpleModeWindow(controller)
    result = PhrasePage(session)
    result.show()
    yield result
    engine.cancel()
    result.stop()
    assert _settled(result)
    preview_controller().set_streaming(active=False)
    result.close()
    session.close()


def _settled(page: PhrasePage) -> bool:
    def idle() -> bool:
        QApplication.processEvents()
        return not page.busy

    return wait_for(idle)


def _say(page: PhrasePage, text: str) -> None:
    page.text.setText(text)
    page.speak_button.click()


def test_message_is_spoken_with_the_voice_of_the_session(
    page: PhrasePage, engine: Engine, speakers: Speakers
) -> None:
    assert "Ирина" in page.voice.text()
    _say(page, "привет   всем")
    assert page.stop_button.isEnabled()
    assert not page.speak_button.isEnabled()
    assert _settled(page)
    assert engine.spoken == speakers.finished == ["привет всем"]
    assert page.status.text() == "Готово."
    assert page.speak_button.isEnabled()


def test_silero_reads_the_checked_text(page: PhrasePage, engine: Engine) -> None:
    page._session.select_voice(SILERO_VOICE)
    _say(page, "мне 5 лет")
    assert _settled(page)
    assert engine.spoken == ["мне пять лет"]


def test_filters_and_the_length_limit_apply(page: PhrasePage, engine: Engine) -> None:
    save_filter_settings(FilterSettings(swear_words=["плохо"], test_text_limit=6))
    _say(page, "плохо")
    assert _settled(page)
    assert "Фильтр не пропустит" in page.status.text()
    _say(page, "хорошо всё")
    assert _settled(page)
    assert engine.spoken == ["хорошо"]


def test_stop_ends_a_running_synthesis(
    page: PhrasePage, engine: Engine, speakers: Speakers
) -> None:
    engine.hold()
    _say(page, "долго")
    assert wait_for(lambda: engine.spoken)
    page.stop_button.click()
    assert _settled(page)
    assert page.status.text() == "Остановлено."
    assert not speakers.started


def test_leaving_the_page_stops_the_playback(page: PhrasePage, speakers: Speakers) -> None:
    speakers.hold()
    _say(page, "долго")
    assert wait_for(lambda: speakers.started)
    page.hide()
    assert _settled(page)
    assert not speakers.finished


def test_running_stream_blocks_the_test(page: PhrasePage, engine: Engine) -> None:
    preview_controller().set_streaming(active=True)
    _say(page, "привет")
    page.speak()
    assert not page.busy
    assert not page.blocked.isHidden()
    assert not engine.spoken
    preview_controller().set_streaming(active=False)
    assert page.blocked.isHidden()
    assert page.speak_button.isEnabled()


def test_error_is_shown_and_the_page_stays_usable(page: PhrasePage, engine: Engine) -> None:
    engine.errors["раз"] = RuntimeError("нет модели")
    _say(page, "раз")
    assert _settled(page)
    assert page.status.text() == "Не удалось озвучить: нет модели"
    _say(page, "два")
    assert _settled(page)
    assert page.status.text() == "Готово."
