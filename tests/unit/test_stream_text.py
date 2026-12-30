"""The text a running chat session speaks."""

from __future__ import annotations

import re
import time
from threading import Event
from unittest.mock import Mock

import pytest
from stream_session import SILERO_VOICE, VOICE, Session, wait_for

from lindoma.chat.twitch_session import TwitchSessionError
from lindoma.core.language import use_language
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.settings_store import SettingsFormatError, update_settings
from lindoma.core.stress import save_dictionary
from lindoma.user_paths import current


@pytest.mark.parametrize(("voice", "spoken"), [(SILERO_VOICE, "сорок два"), (VOICE, "42 😀")])
def test_only_silero_gets_prepared_text(
    monkeypatch: pytest.MonkeyPatch, voice: str, spoken: str
) -> None:
    with Session(monkeypatch, voice=voice) as session:
        session.push("42 😀")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == [spoken]


def test_next_stream_message_uses_saved_word_without_changing_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = FilterSettings(cooldown_seconds=0.0)
    with Session(monkeypatch, voice=SILERO_VOICE, settings=settings) as session:
        session.push("raid 1")
        assert wait_for(lambda: session.controller.played == 1)
        save_dictionary({"raid": "рэйд", "творог": "твор+ог"})
        session.push("raid 2 творог")
        assert wait_for(lambda: session.controller.played == 2)
        assert [row.message.message for row in session.controller.spoken_history] == [
            "raid 1",
            "raid 2 творог",
        ]
    assert session.speakers.finished == ["raid один", "рэйд два твор+ог"]


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
@pytest.mark.parametrize("mode", ["skip", "replace"])
def test_unicode_and_encoded_addresses_are_filtered_in_stream(
    monkeypatch: pytest.MonkeyPatch, platform: str, mode: str
) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, link_mode=mode)
    control = "@streamer asp.net main.py asp\u2024net main\u2024py"
    with Session(monkeypatch, settings=settings, platform=platform) as session:
        session.push(
            "до (example\u2024com) после",
            "почта viewer@example\u2024test",
            "путь example%2eｃｏｍ/watch?user=viewer%40host%2Etest",
            control,
        )
        assert wait_for(lambda: control in session.speakers.finished)
        assert session.controller.running
    expected = ["до (ссылка) после", "почта ссылка", "путь ссылка"] if mode == "replace" else []
    assert session.engine.spoken == session.speakers.finished == [*expected, control]
    assert session.controller.drop_counts == ({"link": 3} if mode == "skip" else {})


def test_message_that_waited_for_the_voice_to_load_is_not_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = Event()

    def load(_voice_id: str) -> None:
        loaded.wait(5)

    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=0.2)
    session = Session(monkeypatch, settings=settings)
    monkeypatch.setattr(session.engine, "ensure_voice", load)
    with session:
        session.push("early")
        assert wait_for(lambda: session.controller.pending_messages)
        time.sleep(0.3)
        loaded.set()
        assert wait_for(lambda: not session.controller.pending_messages)
    assert session.speakers.finished == ["early"]


def test_rejected_texts_are_counted_and_do_not_stop_the_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, swear_words=["сорок"])
    session = Session(monkeypatch, voice=SILERO_VOICE, settings=settings)
    with session:
        session.push("42", "43", "44", "7" * 500, "ок")
        assert wait_for(lambda: session.controller.played == 1)
        assert session.controller.running
    assert session.engine.spoken == ["ок"]
    assert session.controller._dropped_by_reason == {"blocked_word": 3, "expanded_length": 1}
    assert not [text for text, kind in session.statuses if kind == "error"]


def test_unreadable_messages_are_skipped_with_a_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0)
    with Session(monkeypatch, voice=SILERO_VOICE, settings=settings) as session:
        session.push("lol", "GG WP", "xD", "kek", "lol, привет")
        assert wait_for(lambda: session.controller.played == 1)
        assert session.controller.running
    assert session.engine.spoken == ["lol, привет"]
    assert session.controller._dropped_by_reason == {"unreadable": 4}
    skipped = [text for text, _kind in session.statuses if "нет букв, которые читает" in text]
    assert len(skipped) == 4
    assert not [text for text, kind in session.statuses if kind == "error"]


def test_stream_limit_filters_full_message_before_cutting(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, stream_text_limit=3, swear_words=["маяк"])
    with Session(monkeypatch, settings=settings) as session:
        session.push("да маяк", "да всё")
        assert wait_for(lambda: "да " in session.speakers.finished)
    assert session.speakers.finished == ["да "]
    assert session.controller.drop_counts == {"blocked_word": 1}


def test_stream_limit_bounds_replacement(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(
        cooldown_seconds=0.0,
        stream_text_limit=3,
        swear_words=["маяк"],
        swear_mode="replace",
        swear_replacement="скрыто",
    )
    with Session(monkeypatch, settings=settings) as session:
        session.push("маяк тут")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["скр"]


def test_stream_limit_rechecks_prefix_after_cutting(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, stream_text_limit=1, swear_words=["е"])
    with Session(monkeypatch, settings=settings) as session:
        session.push("е\u0308лка", "да")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["д"]
    assert session.controller.drop_counts == {"blocked_word": 1}


def test_stream_rejects_oversized_raw_input(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0)
    with Session(monkeypatch, settings=settings) as session:
        session.push("а" * 4097, "дальше")
        assert wait_for(lambda: "дальше" in session.speakers.finished)
    assert session.engine.spoken == ["дальше"]
    assert session.controller.drop_counts == {"input_length": 1}


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_presets_follow_the_platform_chosen_at_start(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, preset_ids=["youtube_profanity"])
    with Session(monkeypatch, settings=settings, platform=platform) as session:
        session.push("shit", "ok")
        assert wait_for(lambda: "ok" in session.speakers.finished)
    assert session.speakers.finished == (["ok"] if platform == "youtube" else ["shit", "ok"])


def test_zero_age_limit_keeps_old_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=0.0)
    with Session(monkeypatch, settings=settings) as session:
        session.speakers.hold()
        session.push("one", "two")
        assert wait_for(lambda: session.speakers.started == ["one"])
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)


@pytest.mark.parametrize(
    ("platform", "link", "target"),
    [
        ("twitch", "https://www.twitch.tv/Some_Channel", "some_channel"),
        ("youtube", "https://youtu.be/abcdefghi_1", "abcdefghi_1"),
    ],
)
def test_pasted_link_becomes_the_channel(
    monkeypatch: pytest.MonkeyPatch, platform: str, link: str, target: str
) -> None:
    session = Session(monkeypatch, platform=platform)
    session.controller.start(link, session.voice, platform=platform)
    try:
        assert wait_for(lambda: (f"Подключено: #{target}", "connected") in session.statuses)
    finally:
        session.controller.stop()


def test_wrong_link_does_not_start_a_session(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    with pytest.raises(TwitchSessionError):
        session.controller.start("https://example.com/channel", session.voice)
    assert not session.controller.running


def test_session_does_not_start_when_the_filters_are_unreadable() -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"filters": {"swear_words": "слово"}}', encoding="utf-8")
    chat, engine = Mock(), Mock()
    controller = SimpleModeController(engines={"piper": engine}, listener_factory=chat)
    with pytest.raises(SettingsFormatError):
        controller.start("channel_one", VOICE)
    assert not controller.running
    chat.assert_not_called()
    engine.speak.assert_not_called()


def test_statuses_follow_the_language_of_the_interface(monkeypatch: pytest.MonkeyPatch) -> None:
    use_language("en")
    session = Session(monkeypatch, settings=FilterSettings(cooldown_seconds=0.0))
    with session:
        session.push("...", "hello")
        assert wait_for(lambda: session.controller.played == 1)
    texts = [text for text, _kind in session.statuses]
    assert any("skipped (no letters or digits)" in text for text in texts)
    assert not [text for text in texts if re.search("[А-Яа-я]", text)]


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_focus_uses_only_new_addressed_messages_and_does_not_consume_cooldown(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    update_settings(
        current().settings_file,
        lambda data: data.update(
            {
                "focus": {
                    "enabled": True,
                    "twitch_aliases": ["streamer"],
                    "youtube_aliases": ["streamer"],
                    "prefixes": ["question"],
                },
            }
        ),
    )
    settings = FilterSettings(cooldown_seconds=20)
    with Session(monkeypatch, platform=platform, settings=settings) as session:
        session.push("ordinary chat", "@streamer hello", "question: too soon")
        assert wait_for(lambda: session.controller.played == 1)
        assert session.speakers.finished == ["@streamer hello"]
        assert session.controller.drop_counts == {"focus_filtered": 1, "cooldown": 1}


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_focus_respects_moderation_and_original_address_before_cut(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    update_settings(
        current().settings_file,
        lambda data: data.update(
            {
                "focus": {
                    "enabled": True,
                    "twitch_aliases": ["streamer"],
                    "youtube_aliases": ["streamer"],
                    "prefixes": ["question"],
                },
            }
        ),
    )
    settings = FilterSettings(cooldown_seconds=0.0, swear_words=["маяк"], stream_text_limit=12)
    with Session(monkeypatch, platform=platform, settings=settings) as session:
        session.push(
            "@streamer маяк",
            "http://example.test/@streamer",
            "@streamer_two nope",
            "ordinary chat",
            "hello friend @streamer",
        )
        assert wait_for(lambda: session.controller.played == 1)
        assert session.speakers.finished == ["hello friend"]
        assert session.controller.drop_counts == {"blocked_word": 1, "link": 1, "focus_filtered": 2}
