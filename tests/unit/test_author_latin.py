"""Optional nickname adaptation through real stream admission and playback."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from stream_session import SILERO_VOICE, Session, wait_for

from lindoma.chat.listeners import ChatMessage
from lindoma.core import author_speech
from lindoma.core.author_speech import AuthorAnnouncements, AuthorMode, SpeechTarget
from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.core.settings_store import update_settings
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.tts import known_nickname
from lindoma.tts.english_lexicon import LEXICON
from lindoma.tts.silero_text import SileroInputError
from lindoma.ui.author_settings import AuthorSettings
from lindoma.user_paths import current

if TYPE_CHECKING:
    from lindoma.tts.english_lexicon import Lexicon

_TARGET = SpeechTarget("silero", SILERO_VOICE)


def _push(session: Session, user: str, text: str) -> None:
    assert session.chat.events.on_message is not None
    session.chat.events.on_message(ChatMessage(user, text, datetime.now(UTC), "twitch"))


def _announce(*, words: tuple[str, ...] = (), latin_names: bool = True) -> AuthorAnnouncements:
    policy = MessageFilter(FilterSettings(swear_words=list(words))).without_replacements()
    return AuthorAnnouncements(AuthorMode.ALWAYS, policy, latin_names=latin_names)


def test_settings_default_off_save_reopen_and_disable() -> None:
    widget = AuthorSettings()
    assert not widget.latin_names.isChecked()
    assert not widget.latin_names.isEnabled()
    widget.mode.setCurrentIndex(widget.mode.findData(AuthorMode.CHANGE.value))
    widget.latin_names.click()
    widget.save_button.click()
    again = AuthorSettings()
    assert again.latin_names.isChecked()
    assert again.latin_names.isEnabled()
    assert author_speech.load_options() == (AuthorMode.CHANGE, True)
    again.mode.setCurrentIndex(again.mode.findData(AuthorMode.NEVER.value))
    assert not again.latin_names.isEnabled()
    again.save_button.click()
    checker = MessageFilter(FilterSettings())
    saved = AuthorAnnouncements.from_settings(checker)
    assert saved.utterance("привет", "Alex", None, _TARGET) == ("привет", None)


@pytest.mark.parametrize(
    ("enabled", "expected"),
    [
        (False, ["привет hello", "Для Mira: привет"]),
        (True, ["элэкс сорок два: привет hello", "мирэ: Для Mira: привет"]),
    ],
)
def test_real_stream_adapts_only_opted_in_author_not_message_or_mention(
    monkeypatch: pytest.MonkeyPatch, expected: list[str], *, enabled: bool
) -> None:
    author_speech.save(AuthorMode.ALWAYS, latin_names=enabled)
    update_settings(
        current().settings_file,
        lambda data: data.update(
            {
                "test_mixed_ru_en": True,
                "english_pronunciation_aliases_v1": {"Alex": "другоеимя", "hello": "другоеслово"},
            }
        ),
    )
    with Session(monkeypatch, voice=SILERO_VOICE) as session:
        _push(session, "Alex42", "привет hello")
        _push(session, "Mira", "@Mira, привет")
        assert wait_for(lambda: len(session.controller.spoken_history) == 2)
        assert session.speakers.finished == expected
        assert [row.message.message for row in session.controller.spoken_history] == [
            "привет hello",
            "@Mira, привет",
        ]
        assert not session.controller.drop_counts


def test_stream_author_does_not_consume_the_viewer_text_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author_speech.save(AuthorMode.ALWAYS)
    body = "виден текст " * 4 + "из чата!!"
    assert len(body) == 57
    policy = FilterSettings(cooldown_seconds=0, stream_text_limit=60, swear_words=["маркер"])
    with Session(monkeypatch, settings=policy) as session:
        _push(session, "alex", body)
        _push(session, "alex", body + " да дальше")
        _push(session, "alex", body + " да маркер")
        assert wait_for(
            lambda: session.controller.played == 2 and bool(session.controller.drop_counts)
        )
    assert session.speakers.finished == [f"alex: {body}", f"alex: {body} да"]
    assert [row.message.message for row in session.controller.spoken_history] == [
        body,
        body + " да",
    ]
    assert session.controller.drop_counts == {"blocked_word": 1}


@pytest.mark.parametrize(
    "name",
    [
        "Zqxv",
        "Alex_Zqxv",
        "Alеx",
        "Alex Ω",
        "some@example.org",
        "@Alex",
        "42",
        "Alex\u200b",
        "<Alex>",
        "Alex٤٢",
        "X" * 49,
    ],
)
def test_unknown_unsafe_or_inseparably_mixed_name_never_partially_spoken(name: str) -> None:
    assert _announce().utterance("привет", name, None, _TARGET) == ("привет", None)


@pytest.mark.parametrize(
    "marker", ["Alex", "элэкс", "сорок два", "Alex42: привет", "элэкс 42: привет"]
)
def test_original_and_phonetic_then_numeric_name_pass_independent_moderation(marker: str) -> None:
    assert _announce(words=(marker,)).utterance("привет", "Alex42", None, _TARGET) == (
        "привет",
        None,
    )


def test_author_expansion_rejects_prefix_not_body() -> None:
    body = "я" * (MAX_TEXT_LIMIT - len("элэкс сорок два: "))
    assert _announce().utterance(body, "Alex42", None, _TARGET) == (f"элэкс 42: {body}", "alex42")
    over = body + "я"
    assert _announce().utterance(over, "Alex42", None, _TARGET) == (over, None)
    assert _announce().utterance("english", "Alex", None, _TARGET) == ("english", None)


def test_damaged_lexicon_or_non_target_does_not_change_the_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing() -> Lexicon:
        raise SileroInputError(LEXICON)

    monkeypatch.setattr(known_nickname, "load_lexicon", missing)
    assert _announce().utterance("привет", "Alex42", None, _TARGET) == ("привет", None)

    def should_not_load() -> Lexicon:
        raise AssertionError

    monkeypatch.setattr(known_nickname, "load_lexicon", should_not_load)
    assert _announce(latin_names=False).utterance("привет", "Alex42", None, _TARGET) == (
        "привет",
        None,
    )
    cis = SpeechTarget("silero_cis", "silero_cis_ru_baya")
    assert _announce().utterance("привет", "Alex42", None, cis) == ("привет", None)
    piper = SpeechTarget("piper", "ru_RU-irina-medium")
    assert _announce().utterance("привет", "Alex42", None, piper) == ("Alex42: привет", "alex42")


def test_known_name_collision_uses_original_identity_and_unknown_names_leave_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author_speech.save(AuthorMode.CHANGE, latin_names=True)
    with Session(monkeypatch, voice=SILERO_VOICE) as session:
        _push(session, "Alex42", "первый")
        _push(session, "ALEX42", "второй")
        _push(session, "Alex_42", "третий")
        _push(session, "Zqxv", "четвёртый")
        _push(session, "Mira", "пятый")
        assert wait_for(lambda: len(session.controller.spoken_history) == 5)
        assert session.speakers.finished == [
            "элэкс сорок два: первый",
            "второй",
            "элэкс сорок два: третий",
            "четвёртый",
            "мирэ: пятый",
        ]
        assert not session.controller.drop_counts


def test_skipped_prefetched_utterance_does_not_consume_latin_author(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author_speech.save(AuthorMode.CHANGE, latin_names=True)
    with Session(monkeypatch, voice=SILERO_VOICE) as session:
        session.speakers.hold()
        try:
            _push(session, "Alex42", "первый")
            assert wait_for(lambda: bool(session.speakers.started))
            _push(session, "Alex42", "второй")
            assert wait_for(lambda: session.engine.spoken == ["элэкс сорок два: первый", "второй"])
            current_id = session.controller.active_message_id
            assert current_id is not None
            assert session.controller.skip(current_id)
        finally:
            session.speakers.free.set()
        _push(session, "Alex42", "третий")
        assert wait_for(lambda: len(session.controller.spoken_history) == 2)
        assert session.speakers.finished == ["элэкс сорок два: второй", "третий"]
        assert session.controller.drop_counts == {"skipped": 1}
        assert [row.message.message for row in session.controller.spoken_history] == [
            "второй",
            "третий",
        ]


def test_stream_admission_drops_blocked_body_but_omits_only_rejected_author(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author_speech.save(AuthorMode.ALWAYS, latin_names=True)
    policy = FilterSettings(cooldown_seconds=0, swear_words=["Mira", "элэкс", "тестовыймаркер"])
    with Session(monkeypatch, voice=SILERO_VOICE, settings=policy) as session:
        for name, body in (
            ("Mira", "один"),
            ("Alex42", "два"),
            ("Zqxv", "три"),
            ("Alеx", "четыре"),
            ("user@example.org", "пять"),
            ("Mira", "тестовыймаркер"),
        ):
            _push(session, name, body)
        assert wait_for(lambda: len(session.controller.spoken_history) == 5)
        assert session.speakers.finished == ["один", "два", "три", "четыре", "пять"]
        assert session.controller.drop_counts == {"blocked_word": 1}
