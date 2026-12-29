"""The test chat: the same speech as in the stream, without a chat."""

from __future__ import annotations

from threading import Event, get_ident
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

from lindoma.core import audio_devices, mention_speech
from lindoma.core.message_filters import FilterSettings, save_filter_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.voice_effect import UNAVAILABLE, EffectError, EffectSettings, save_effect_settings
from lindoma.core.voice_options import VoiceOption
from lindoma.core.voice_settings import save_voice_tuning
from lindoma.tts.silero_errors import FAILURES
from lindoma.ui import phrase_page
from lindoma.ui.phrase_page import HISTORY_LINES, PhrasePage
from lindoma.ui.preview_controller import preview_controller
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


def test_name_only_speech_preserves_test_chat_input(page: PhrasePage, engine: Engine) -> None:
    mention_speech.save(mention_speech.MentionSettings("name"))
    save_filter_settings(FilterSettings(link_mode="replace"))
    text = "@Alex, для @Mira: viewer@example.test"
    _say(page, text)
    assert _settled(page)
    assert engine.spoken == ["Alex, для Mira: ссылка"]
    assert page.text.text() == text


@pytest.mark.parametrize(
    ("mode", "spoken"), [("skip", []), ("replace", ["Для Alex: до ссылка после"])]
)
def test_email_before_mention_in_test_chat(
    page: PhrasePage, engine: Engine, mode: str, spoken: list[str]
) -> None:
    save_filter_settings(FilterSettings(link_mode=mode))
    _say(page, "@Alex до viewer@example。test после")
    assert _settled(page)
    assert engine.spoken == spoken


@pytest.mark.parametrize("mode", ["skip", "replace"])
def test_test_chat_does_not_speak_url_path_after_email(
    page: PhrasePage, engine: Engine, mode: str
) -> None:
    save_filter_settings(FilterSettings(link_mode=mode))
    _say(page, "до https://example.test/users/alex@example.test/profile после")
    assert _settled(page)
    assert engine.spoken == (["до ссылка после"] if mode == "replace" else [])


@pytest.mark.parametrize("mode", ["skip", "replace"])
@pytest.mark.parametrize(
    "address", ["example\u2024com", "viewer@example\u2024test", '"viewer team"@example\u2024test']
)
def test_one_dot_leader_is_filtered_in_test_chat(
    page: PhrasePage, engine: Engine, speakers: Speakers, mode: str, address: str
) -> None:
    save_filter_settings(FilterSettings(link_mode=mode))
    _say(page, f"до ({address}) после")
    assert _settled(page)
    _say(page, "@streamer asp.net main.py")
    assert _settled(page)
    expected = ["до (ссылка) после"] if mode == "replace" else []
    assert engine.spoken == speakers.finished == [*expected, "Для streamer: asp.net main.py"]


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


@pytest.mark.parametrize("use_slider", [True, False])
def test_voice_change_keeps_explicit_test_volume(
    page: PhrasePage, played: Mock, *, use_slider: bool
) -> None:
    save_voice_tuning(VOICE, 1, 1.5)
    save_voice_tuning(SILERO_VOICE, 1, 1.2)
    settings = page.settings
    settings.refresh()
    saved = current().settings_file.read_bytes()
    if use_slider:
        settings.volume_slider.setValue(1)
    else:
        settings.volume.setValue(0.01)
    for voice_id, expected_rate in ((SILERO_VOICE, 120), (VOICE, 150)):
        settings.voice.setCurrentIndex(settings.voice.findData(voice_id))
        assert _settled(page)
        assert settings.speed.value() == expected_rate
        assert settings.volume.value() == 0.01
        assert settings.volume_slider.value() == 1
        _say(page, "привет")
        assert _settled(page)
        assert played.call_args.args[2] == pytest.approx(0.0001)
    assert current().settings_file.read_bytes() == saved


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


def test_mixed_english_uses_selected_voice_offline(page: PhrasePage, engine: Engine) -> None:
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    assert not page.settings.mixed.isHidden()
    assert not page.settings.mixed.isChecked()
    page.settings.mixed.click()
    _say(page, "го next game 120 FPS")
    assert _settled(page)
    assert engine.spoken == ["го некст гейм сто двадцать эф пи эс"]
    assert page.history.toPlainText().endswith("го next game 120 FPS")
    page._session.select_voice(VOICE)
    page.settings.refresh()
    assert page.settings.mixed.isHidden()


def test_mixed_english_checks_phonetic_before_dispatch(page: PhrasePage, engine: Engine) -> None:
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    save_filter_settings(FilterSettings(swear_words=["гейм"]))
    _say(page, "next game")
    assert _settled(page)
    assert not engine.spoken
    assert not page.history.toPlainText()


def test_mixed_preparation_is_off_gui_and_cancel_prevents_dispatch(
    page: PhrasePage, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lindoma.tts import mixed_ru_en
    from lindoma.tts.english_lexicon import Lexicon, load_lexicon

    entered, finish = Event(), Event()
    threads: list[int] = []

    def delayed() -> Lexicon:
        threads.append(get_ident())
        entered.set()
        assert finish.wait(3)
        return load_lexicon()

    monkeypatch.setattr(mixed_ru_en, "load_lexicon", delayed)
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "hello")
    assert entered.wait(1)
    page.stop_button.click()
    finish.set()
    assert _settled(page)
    assert threads
    assert get_ident() not in threads
    assert not engine.spoken
    assert not page.history.toPlainText()


@pytest.mark.parametrize(
    ("mode", "prefix", "expected"),
    [
        ("for", "", "Для элэкс: хэлоу"),
        ("addressed", "", "Обращение к элэкс: хэлоу"),
        ("name", "", "элэкс хэлоу"),
        ("legacy", "", "Собака элэкс хэлоу"),
        ("custom", "Welcome", "уэлкэм элэкс: хэлоу"),
        ("custom", "invalid@", "Для элэкс: хэлоу"),
    ],
)
def test_mixed_english_and_all_mention_modes(
    page: PhrasePage,
    engine: Engine,
    mode: str,
    prefix: str,
    expected: str,
) -> None:
    from lindoma.core.settings_store import update_settings

    update_settings(
        current().settings_file,
        lambda data: data.update(mention_mode=mode, mention_prefix=prefix),
    )
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "@Alex hello")
    assert _settled(page)
    assert engine.spoken == [expected]
    assert page.history.toPlainText().endswith("@Alex hello")


@pytest.mark.parametrize(
    ("mode", "expect"),
    [
        ("replace", ["Для элэкс и мирэ: хэлоу ссылка ссылка"]),
        ("skip", []),
    ],
)
def test_mixed_multiple_mentions_with_private_addresses(
    page: PhrasePage, engine: Engine, mode: str, expect: list[str]
) -> None:
    save_filter_settings(FilterSettings(link_mode=mode))
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "@Alex @Mira hello viewer+tag@example.test https://example.test/@Hidden")
    assert _settled(page)
    assert engine.spoken == expect
    displayed = page.history.toPlainText()
    assert "example.test" not in displayed
    assert "viewer" not in displayed
    assert "@Hidden" not in displayed
    assert bool(displayed) == bool(expect)


@pytest.mark.parametrize("word", ["Alex", "элэкс", "Welcome", "уэлкэм", "Для"])
def test_mixed_mentions_follow_moderation(
    page: PhrasePage,
    engine: Engine,
    word: str,
) -> None:
    from lindoma.core.settings_store import update_settings

    if word in ("Welcome", "уэлкэм"):
        update_settings(
            current().settings_file,
            lambda data: data.update(mention_mode="custom", mention_prefix="Welcome"),
        )
    save_filter_settings(FilterSettings(swear_words=[word]))
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "@Alex hello")
    assert _settled(page)
    assert not engine.spoken
    assert not page.history.toPlainText()


def test_mixed_youtube_dotted_mention_and_emoji_reach_selected_engine(
    page: PhrasePage, engine: Engine
) -> None:
    page._session.show_youtube()
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "@Mira.Smith hello 👩‍💻")
    assert _settled(page)
    assert engine.spoken == ["Для мирэ смис: хэлоу"]
    assert page.history.toPlainText().endswith("@Mira.Smith hello 👩‍💻")


def test_default_mention_uses_unadapted_text_for_russian_voice(
    page: PhrasePage,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.tts import mixed_ru_en

    monkeypatch.setattr(mixed_ru_en, "load_lexicon", Mock(side_effect=AssertionError))
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    assert not page.settings.mixed.isChecked()
    _say(page, "@Alex привет")
    assert _settled(page)
    assert engine.spoken == ["Для Alex: привет"]


def test_clipped_mention_is_not_pronounced_in_parts(page: PhrasePage, engine: Engine) -> None:
    save_filter_settings(FilterSettings(test_text_limit=10))
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "привет @Alex hello")
    assert _settled(page)
    assert engine.spoken == ["привет"]


def test_replacement_after_mixed_mention_is_audible_but_not_blocked_name(
    page: PhrasePage, engine: Engine
) -> None:
    save_filter_settings(
        FilterSettings(swear_words=["элэкс"], swear_mode="replace", swear_replacement="скрыто")
    )
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "@Alex hello")
    assert _settled(page)
    assert engine.spoken == ["Для скрыто: хэлоу"]
    assert page.history.toPlainText().endswith("Для скрыто: хэлоу")


def test_editable_english_aliases_saved_and_applied_by_real_test_chat(
    page: PhrasePage, engine: Engine
) -> None:
    from lindoma.ui.pronunciation_section import PronunciationSection

    section = PronunciationSection()
    editor = section.english_aliases
    editor.words.setPlainText("good game = гуд гейм\nAlex = алекс")
    editor.save_button.click()
    assert editor.status.property("role") == "success"
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    _say(page, "@Alex привет")
    assert _settled(page)
    assert engine.spoken == ["Для Alex: привет"]
    page.settings.mixed.click()
    _say(page, "@Alex good game")
    assert _settled(page)
    assert engine.spoken[-1] == "Для алекс: гуд гейм"
    assert page.history.toPlainText().endswith("@Alex good game")


def test_bad_alias_edit_preserves_draft_and_previous_spoken_result(
    page: PhrasePage, engine: Engine
) -> None:
    from lindoma.ui.pronunciation_section import PronunciationSection

    section = PronunciationSection()
    editor = section.english_aliases
    editor.words.setPlainText("hello = хэлло")
    editor.save_button.click()
    editor.words.setPlainText("hello = https://example.test")
    editor.save_button.click()
    assert editor.status.property("role") == "error"
    assert editor.words.toPlainText() == "hello = https://example.test"
    reopened = PronunciationSection()
    assert reopened.english_aliases.words.toPlainText() == "hello = хэлло"
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "hello")
    assert _settled(page)
    assert engine.spoken == ["хэлло"]


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("ru", "Фильтр не пропустит сообщение: словарь английских произношений повреждён."),
        ("en", "The filter skips this: English pronunciation aliases are invalid."),
    ],
)
def test_invalid_english_alias_dictionary_shows_localized_warning(
    page: PhrasePage, engine: Engine, language: str, expected: str
) -> None:
    from lindoma.core.language import use_language
    from lindoma.core.settings_store import update_settings

    use_language(language)
    update_settings(
        current().settings_file,
        lambda data: data.update(english_pronunciation_aliases_v1={"hello": "@invalid"}),
    )
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    page.settings.mixed.click()
    _say(page, "hello")
    assert _settled(page)
    assert page.status.text() == expected
    assert page.status.property("role") == "warning"
    assert not engine.spoken
    assert not page.history.toPlainText()


def test_shared_dictionary_applies_to_test_chat_and_preview(
    page: PhrasePage, engine: Engine
) -> None:
    from lindoma.ui.pronunciation_section import PronunciationSection

    section = PronunciationSection()
    section.words.setPlainText("творог = твор+ог\nraid = рэйд")
    assert section.save()
    assert PronunciationSection().words.toPlainText().splitlines() == [
        "творог = твор+ог",
        "raid = рэйд",
    ]
    page._session.select_voice(SILERO_VOICE)
    page.settings.refresh()
    for mixed in (False, True):
        page.settings.mixed.setChecked(mixed)
        _say(page, "творог raid 2")
        assert _settled(page)
        assert engine.spoken[-1] == "твор+ог рэйд два"
