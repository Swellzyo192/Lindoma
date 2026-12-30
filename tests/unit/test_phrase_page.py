"""The test chat: the same speech as in the stream, without a chat."""

from __future__ import annotations

from threading import Event
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from rvc_server import MODEL_ID, RvcServer, make_wav
from silero_process import FakeSilero
from stream_session import SILERO_VOICE, VOICE, Engine, Speakers, wait_for

from lindoma.core import audio_devices
from lindoma.core.message_filters import FilterSettings, save_filter_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.voice_effect import UNAVAILABLE, EffectError, EffectSettings, save_effect_settings
from lindoma.core.voice_options import VoiceOption
from lindoma.core.voice_settings import save_voice_tuning
from lindoma.tts.silero_errors import FAILURES
from lindoma.ui import phrase_page
from lindoma.ui.phrase_page import HISTORY_LINES, PhrasePage
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.pronunciation_section import PronunciationSection
from lindoma.ui.simple_mode import SimpleModeWindow
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from PyQt6.QtWidgets import QWidget

mouse_click = cast("Callable[[QWidget, Qt.MouseButton], None]", QTest.mouseClick)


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
    assert "Ирина" in page.settings.voice.currentText()
    _say(page, "привет   всем")
    assert page.stop_button.isEnabled()
    assert not page.speak_button.isEnabled()
    assert _settled(page)
    assert engine.spoken == speakers.finished == ["привет всем"]
    assert page.status.text() == "Готово."
    assert page.speak_button.isEnabled()


@pytest.mark.parametrize("mode", ["skip", "replace"])
@pytest.mark.parametrize(
    "address",
    [
        "example\u2024com",
        "viewer@example\u2024test",
        "example%2eｃｏｍ/watch?user=viewer%40host%2Etest",
    ],
)
def test_unicode_and_encoded_addresses_are_filtered_in_test_chat(
    page: PhrasePage, engine: Engine, speakers: Speakers, mode: str, address: str
) -> None:
    save_filter_settings(FilterSettings(link_mode=mode))
    _say(page, f"до ({address}) после")
    assert _settled(page)
    control = "@streamer asp.net main.py asp\u2024net main\u2024py"
    _say(page, control)
    assert _settled(page)
    expected = ["до (ссылка) после"] if mode == "replace" else []
    assert engine.spoken == speakers.finished == [*expected, control]


def test_test_chat_ignores_author_announcement_option(page: PhrasePage, engine: Engine) -> None:
    save_filter_settings(FilterSettings(announce_author=True))
    _say(page, "hello")
    assert _settled(page)
    assert engine.spoken == ["hello"]


def test_all_four_features_leave_test_chat_as_a_manual_phrase_player(
    page: PhrasePage,
    engine: Engine,
) -> None:
    from lindoma.core import focus_mode, stress
    from lindoma.core.queue_settings import QueueSettings, save_queue_settings

    stress.save_dictionary({"raid": "рэйд"})
    focus_mode.save(focus_mode.FocusSettings(enabled=True, twitch_aliases=("streamer",)))
    save_queue_settings(QueueSettings(group_duplicates=True))
    save_filter_settings(FilterSettings(announce_author=True))
    page._session.select_voice(SILERO_VOICE)
    for _ in range(2):
        _say(page, "Скоро raid 42")
        assert _settled(page)
    assert engine.spoken == ["Скоро рэйд сорок два", "Скоро рэйд сорок два"]


def test_silero_reads_the_checked_text(page: PhrasePage, engine: Engine) -> None:
    page._session.select_voice(SILERO_VOICE)
    _say(page, "мне 5 лет")
    assert _settled(page)
    assert engine.spoken == ["мне пять лет"]


def test_saved_english_word_reaches_test_chat(page: PhrasePage, engine: Engine) -> None:
    section = PronunciationSection()
    section.words.setPlainText("творог = твор+ог\nraid = рэйд")
    section.save_button.click()
    assert section.status.property("role") == "success"
    page._session.select_voice(SILERO_VOICE)
    _say(page, "RAID, творог 42")
    assert _settled(page)
    assert engine.spoken == ["рэйд, твор+ог сорок два"]


def test_filters_and_the_length_limit_apply(page: PhrasePage, engine: Engine) -> None:
    save_filter_settings(FilterSettings(swear_words=["плохо"], test_text_limit=6))
    _say(page, "плохо")
    assert _settled(page)
    assert "Фильтр не пропустит" in page.status.text()
    _say(page, "хорошо всё")
    assert _settled(page)
    assert engine.spoken == ["хорошо"]


def test_test_chat_paste_is_filtered_before_the_spoken_limit(
    page: PhrasePage, engine: Engine
) -> None:
    save_filter_settings(FilterSettings(swear_words=["маяк"], test_text_limit=8))
    page.hide()
    page.show()
    message = "привет мир маяк"
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    clipboard.setText(message)
    page.text.paste()
    page.speak_button.click()
    assert _settled(page)
    assert not engine.spoken
    assert page.text.text() == message
    assert "Фильтр не пропустит" in page.status.text()


@pytest.mark.parametrize("message", ["а" * 4097, "😀" * 4096 + "а"])
def test_test_chat_rejects_oversized_raw_paste(
    page: PhrasePage, engine: Engine, message: str
) -> None:
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    clipboard.setText(message)
    page.text.paste()
    page.speak_button.click()
    assert _settled(page)
    assert not engine.spoken
    assert page.text.text() == message
    assert "Фильтр не пропустит" in page.status.text()


def test_message_with_a_blocked_word_is_spoken_with_the_phrase(
    page: PhrasePage, engine: Engine
) -> None:
    settings = FilterSettings(
        swear_words=["плохо"], swear_mode="replace", swear_replacement="слово скрыто"
    )
    save_filter_settings(settings)
    _say(page, "всё плохо")
    assert _settled(page)
    assert engine.spoken == ["всё слово скрыто"]
    assert page.text.text() == "всё плохо"


@pytest.mark.parametrize("mode", ["skip", "replace"])
@pytest.mark.parametrize(("term", "marker"), [("кот", "кoт"), ("cat", "cаt")])
def test_mixed_letters_in_test_chat(
    page: PhrasePage, engine: Engine, mode: str, term: str, marker: str
) -> None:
    save_filter_settings(
        FilterSettings(swear_words=[term], swear_mode=mode, swear_replacement="скрыто")
    )
    _say(page, f"до {marker} после {marker}123")
    assert _settled(page)
    assert engine.spoken == ([] if mode == "skip" else [f"до скрыто после {marker}123"])
    assert page.text.text() == f"до {marker} после {marker}123"


def test_nothing_is_spoken_when_the_filters_are_unreadable(
    page: PhrasePage, engine: Engine
) -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"filters": {"swear_words": "плохо"}}', encoding="utf-8")
    page.hide()
    page.show()
    _say(page, "плохо")
    assert _settled(page)
    assert "settings.json" in page.status.text()
    assert not engine.spoken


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


def test_opening_the_page_loads_the_process_of_the_voice(
    page: PhrasePage, speakers: Speakers, tmp_path: Path
) -> None:
    silero = FakeSilero(tmp_path)
    page._session.controller._engines["silero"] = silero
    page._session.select_voice(SILERO_VOICE)
    page.hide()
    page.show()
    assert page.status.text() == "Загружаю голос…"
    assert _settled(page)
    assert page.status.text() == "Голос готов."
    assert silero.has_warm_worker
    assert not speakers.started
    page.hide()
    assert not silero.has_warm_worker


def test_failed_self_check_is_explained(page: PhrasePage, tmp_path: Path) -> None:
    silero = FakeSilero(tmp_path)
    silero.first_reply = "exit"
    page._session.controller._engines["silero"] = silero
    page._session.select_voice(SILERO_VOICE)
    page.hide()
    page.show()
    assert _settled(page)
    assert FAILURES["process_failed"][0] in page.status.text()


@pytest.fixture
def played(page: PhrasePage, monkeypatch: pytest.MonkeyPatch) -> Mock:
    play = Mock()
    monkeypatch.setattr(page._output, "play", play)
    return play


def test_own_settings_do_not_reach_the_stream(page: PhrasePage, played: Mock) -> None:
    save_voice_tuning(VOICE, 0.5, 1.5)
    save_voice_tuning(SILERO_VOICE, 0.8, 1.2)
    before = current().settings_file.read_bytes()
    settings = page.settings
    settings.voice.setCurrentIndex(settings.voice.findData(SILERO_VOICE))
    assert (settings.speed.value(), settings.volume.value()) == (120, 80)
    settings.speed.setValue(200)
    settings.volume_slider.setValue(1)
    settings.device.setCurrentIndex(settings.device.findData(""))
    assert _settled(page)
    _say(page, "привет")
    assert _settled(page)
    assert played.call_args.args[2:] == (pytest.approx(0.0001), "")
    assert page._session.voice.selected_id() == VOICE
    assert current().settings_file.read_bytes() == before


def test_settings_follow_the_stream_until_they_are_changed(page: PhrasePage) -> None:
    save_voice_tuning(VOICE, 0.5, 1.5)
    page.settings.refresh()
    assert (page.settings.speed.value(), page.settings.volume.value()) == (150, 50)
    page.settings.speed.setValue(70)
    save_voice_tuning(VOICE, 0.9, 1.1)
    page.settings.refresh()
    assert (page.settings.speed.value(), page.settings.volume.value()) == (70, 50)


def test_history_keeps_the_last_spoken_phrases(
    page: PhrasePage, engine: Engine, played: Mock
) -> None:
    for number in range(HISTORY_LINES + 1):
        _say(page, f"фраза {number}")
        assert _settled(page)
    engine.errors["мимо"] = RuntimeError("нет модели")
    _say(page, "мимо")
    assert _settled(page)
    lines = page.history.toPlainText().splitlines()
    assert played.call_count == HISTORY_LINES + 1
    assert len(lines) == HISTORY_LINES
    assert lines[-1].endswith(f": фраза {HISTORY_LINES}")


def test_counter_shows_the_limit(page: PhrasePage) -> None:
    page.text.setText("привет")
    assert page.counter.text() == f"6 / {FilterSettings().test_text_limit}"


def test_changing_the_engine_closes_the_process_of_the_previous_voice(
    page: PhrasePage, tmp_path: Path
) -> None:
    silero = FakeSilero(tmp_path)
    page._session.controller._engines["silero"] = silero
    voice = page.settings.voice
    voice.setCurrentIndex(voice.findData(SILERO_VOICE))
    assert _settled(page)
    assert silero.has_warm_worker
    voice.setCurrentIndex(voice.findData(VOICE))
    assert not silero.has_warm_worker


def test_effect_changes_the_test_message(
    page: PhrasePage, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    played: list[bytes] = []

    def play(wav: bytes, _cancel: Event, _gain: float, _output: str | None) -> None:
        played.append(wav)

    monkeypatch.setattr(engine, "speak", Mock(return_value=make_wav()))
    monkeypatch.setattr(page._output, "play", play)
    with RvcServer() as server:
        settings = EffectSettings(enabled=True, port=server.port, model_id=MODEL_ID)
        save_effect_settings(settings)
        _say(page, "раз")
        assert _settled(page)
        assert page.status.text() == "Готово."
        server.status = 404
        _say(page, "два")
        assert _settled(page)
        assert "модель не загружена" in page.status.text()
        server.hold()
        _say(page, "три")
        assert wait_for(lambda: len(server.requests) == 3)
        page.stop_button.click()
        assert _settled(page)
        assert page.status.text() == "Остановлено."
    assert played == [server.reply, make_wav()]


@pytest.mark.parametrize("handoff", ["before_audio", "cancelled_backend_return"])
def test_stop_during_playback_handoff_never_records_history(
    page: PhrasePage, speakers: Speakers, monkeypatch: pytest.MonkeyPatch, handoff: str
) -> None:
    entered, proceed = Event(), Event()
    real_play = page._output.play

    def delayed_play(wav: bytes, cancel: Event, gain: float, output: str | None) -> None:
        entered.set()
        assert proceed.wait(5)
        if handoff == "before_audio":
            real_play(wav, cancel, gain, output)
        else:
            assert cancel.is_set()

    monkeypatch.setattr(page._output, "play", delayed_play)
    page.text.setText("проверка")
    mouse_click(page.speak_button, Qt.MouseButton.LeftButton)
    try:
        assert wait_for(entered.is_set)
        mouse_click(page.stop_button, Qt.MouseButton.LeftButton)
    finally:
        proceed.set()
    assert _settled(page)
    assert page.status.text() == "Остановлено."
    assert not page.history.toPlainText()
    assert not speakers.finished
    assert page.text.text() == "проверка"
    assert page.speak_button.isEnabled()


def test_stop_during_actual_audio_write_keeps_only_completed_history(
    page: PhrasePage, speakers: Speakers
) -> None:
    _say(page, "прошлая реплика")
    assert _settled(page)
    before = page.history.toPlainText()
    assert before.endswith(": прошлая реплика")
    speakers.hold()
    page.text.setText("незаконченная реплика")
    mouse_click(page.speak_button, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: len(speakers.started) == 2)
    mouse_click(page.stop_button, Qt.MouseButton.LeftButton)
    assert _settled(page)
    assert page.status.text() == "Остановлено."
    assert page.history.toPlainText() == before
    assert speakers.finished == ["прошлая реплика"]
    assert page.text.text() == "незаконченная реплика"


def test_effect_failure_preserves_completed_dry_audio_but_stop_overrides_it(
    page: PhrasePage, speakers: Speakers, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, proceed = Event(), Event()
    block = False

    def failed_effect(_wav: bytes, _cancelled: Callable[[], bool]) -> bytes:
        if block:
            entered.set()
            assert proceed.wait(5)
        raise EffectError(UNAVAILABLE)

    monkeypatch.setattr(phrase_page, "apply_effect", failed_effect)
    _say(page, "сухой голос")
    assert _settled(page)
    assert page.status.property("role") == "warning"
    before = page.history.toPlainText()
    assert before.endswith(": сухой голос")
    assert speakers.finished == ["сухой голос"]
    block = True
    page.text.setText("не озвучивать")
    mouse_click(page.speak_button, Qt.MouseButton.LeftButton)
    try:
        assert wait_for(entered.is_set)
        mouse_click(page.stop_button, Qt.MouseButton.LeftButton)
    finally:
        proceed.set()
    assert _settled(page)
    assert page.status.text() == "Остановлено."
    assert page.history.toPlainText() == before
    assert page.text.text() == "не озвучивать"
    assert speakers.finished == ["сухой голос"]
