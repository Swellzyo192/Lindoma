"""Optional authors in the actual speech worker, without altering the shown chat."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from stream_session import SILERO_VOICE, VOICE, Chat, Engine, Session, wait_for

from lindoma.chat.listeners import TwitchListener, YouTubeListener
from lindoma.chat.youtube_text import YouTubeItem
from lindoma.core.author_speech import SpeechTarget, utterance
from lindoma.core.message_filters import FilterSettings, MessageFilter, load_filter_settings
from lindoma.core.settings_store import update_settings
from lindoma.tts.silero_text import SileroInputError
from lindoma.user_paths import current


def _settings(**extra: object) -> FilterSettings:
    enabled = extra.pop("announce_author", True)
    data = {"cooldown_seconds": 0.0, **extra}
    update_settings(
        current().settings_file,
        lambda profile: profile.update(
            {
                "author_speech": "change" if enabled is True else "never",
                "filters": data,
            }
        ),
    )
    return load_filter_settings()


def send(session: Session, user: str, text: str) -> None:
    if session.platform == "twitch":
        twitch = TwitchListener()
        twitch._connected = True
        twitch.set_event_listener(session.chat.events)
        twitch._receive(SimpleNamespace(text=text, chatter=SimpleNamespace(display_name=user)))
    else:
        youtube = YouTubeListener()
        youtube.set_event_listener(session.chat.events)
        youtube._dispatch(YouTubeItem("synthetic-id", user, text))


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_name_changes_only_after_played_messages(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    with Session(monkeypatch, platform=platform, settings=_settings()) as session:
        for author, text in [("Alex", "hello"), ("Alex", "again"), ("Bob", "hi"), ("Alex", "last")]:
            send(session, author, text)
        assert wait_for(lambda: session.controller.played == 4)
    assert session.speakers.finished == ["Alex: hello", "again", "Bob: hi", "Alex: last"]
    assert [row.message.message for row in session.controller.spoken_history] == [
        "hello",
        "again",
        "hi",
        "last",
    ]


def test_prefetch_is_recomputed_after_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    with Session(monkeypatch, settings=_settings()) as session:
        session.speakers.hold()
        send(session, "Alex", "first")
        assert wait_for(lambda: session.speakers.started)
        send(session, "Alex", "second")
        assert wait_for(lambda: len(session.engine.spoken) == 2)
        assert session.engine.spoken == ["Alex: first", "second"]
        active_id = session.controller.active_message_id
        assert active_id is not None
        assert session.controller.skip(active_id)
        assert wait_for(lambda: session.speakers.started == ["Alex: first", "Alex: second"])
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["Alex: second"]
    assert session.controller.drop_counts == {"skipped": 1}


def test_unsafe_author_does_not_change_approved_body(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        swear_words=["marker", "Alex: hello"],
        swear_mode="replace",
        swear_replacement="safe",
        stream_text_limit=5,
    )
    with Session(monkeypatch, settings=settings) as session:
        for author, text in [("marker", "hello"), ("Alex", "hello"), ("Bob", "hello extra")]:
            send(session, author, text)
        assert wait_for(lambda: session.controller.played == 3)
    assert session.speakers.finished == ["hello", "hello", "Bob: hello"]


@pytest.mark.parametrize(
    "name",
    [
        "https://example.test",
        "viewer@example.com",
        "<speak>Alex</speak>",
        "A\u200bB",
        "A\nB",
        "x" * 49,
        "1234",
        "!!!",
        "",
        "user/name",
    ],
)
def test_untrusted_names_are_omitted(name: str) -> None:
    result = utterance(
        "hello",
        name,
        None,
        SpeechTarget("piper", VOICE),
        MessageFilter(FilterSettings(announce_author=True)),
    )
    assert result.text == "hello"
    assert result.after is None


@pytest.mark.parametrize("name", ["Alex", "Ира", "xX_Dragon_123", "Aлекс", "café"])
def test_name_is_not_guessed_or_automatically_rewritten(name: str) -> None:
    result = utterance(
        "hello",
        name,
        None,
        SpeechTarget("piper", VOICE),
        MessageFilter(FilterSettings(announce_author=True)),
    )
    assert result.text == f"{name}: hello"
    assert result.after == name


def test_overlong_composed_phrase_keeps_body() -> None:
    body = "а" * 999
    result = utterance(
        body,
        "Alex",
        None,
        SpeechTarget("piper", VOICE),
        MessageFilter(FilterSettings(announce_author=True)),
    )
    assert result.text == body
    assert result.after is None


def test_number_and_stress_preparation_and_moderation_use_exact_final_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.core.stress import save_dictionary

    save_dictionary({"замок": "з+амок"})
    settings = _settings(swear_words=["сорок"], swear_mode="skip")
    with Session(monkeypatch, voice=SILERO_VOICE, settings=settings) as session:
        send(session, "замок", "привет 2")
        send(session, "Ира40", "хорошо")
        send(session, "Alex", "привет")
        send(session, "Ира", "hello")
        send(session, "Ира", "мир")
        assert wait_for(lambda: session.controller.played == 4)
    assert session.speakers.finished == ["з+амок: привет два", "хорошо", "привет", "Ира: мир"]
    assert session.controller.drop_counts == {"unreadable": 1}


def test_failed_or_unsafe_other_author_does_not_incorrectly_suppress_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Session(monkeypatch, settings=_settings(swear_words=["blocked"])) as session:
        session.engine.errors["Alex: failure"] = RuntimeError("synthetic")
        for user, text in [
            ("Alex", "failure"),
            ("Alex", "hello"),
            ("blocked", "okay"),
            ("Alex", "again"),
        ]:
            send(session, user, text)
        assert wait_for(lambda: session.controller.played == 3)
    assert session.speakers.finished == ["Alex: hello", "okay", "Alex: again"]
    assert session.controller.drop_counts == {"failed": 1}


@pytest.mark.parametrize("late_error", [RuntimeError(), SileroInputError("unreadable")])
def test_stale_speculative_error_is_discarded_after_skip(
    monkeypatch: pytest.MonkeyPatch,
    late_error: Exception,
) -> None:
    with Session(monkeypatch, settings=_settings()) as session:
        session.speakers.hold()
        session.engine.errors["second"] = late_error
        send(session, "Alex", "first")
        assert wait_for(lambda: session.speakers.started == ["Alex: first"])
        send(session, "Alex", "second")
        assert wait_for(lambda: session.engine.spoken == ["Alex: first", "second"])
        active = session.controller.active_message_id
        assert active is not None
        assert session.controller.skip(active)
        assert wait_for(lambda: session.speakers.started == ["Alex: first", "Alex: second"])
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["Alex: second"]
    assert session.controller.drop_counts == {"skipped": 1}
    assert not [text for text, kind in session.statuses if kind == "error"]


def test_completed_first_prefetches_second_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    with Session(monkeypatch, settings=_settings()) as session:
        session.speakers.hold()
        send(session, "Alex", "first")
        assert wait_for(lambda: session.speakers.started == ["Alex: first"])
        send(session, "Alex", "second")
        assert wait_for(lambda: session.engine.spoken == ["Alex: first", "second"])
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == session.engine.spoken == ["Alex: first", "second"]


@pytest.mark.parametrize("late_error", [RuntimeError(), SileroInputError("unreadable")])
def test_skipped_synthesis_does_not_commit_author_state(
    monkeypatch: pytest.MonkeyPatch,
    late_error: Exception,
) -> None:
    with Session(monkeypatch, settings=_settings()) as session:
        session.engine.hold()
        session.engine.errors["Alex: first"] = late_error
        send(session, "Alex", "first")
        send(session, "Alex", "second")
        assert wait_for(lambda: session.engine.spoken == ["Alex: first"])
        current_item = session.controller.inflight_message
        assert current_item is not None
        assert session.controller.skip(current_item.message_id)
        session.engine.free.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["Alex: second"]
    assert session.controller.drop_counts == {"skipped": 1}


def test_playback_failure_does_not_commit_author_state(monkeypatch: pytest.MonkeyPatch) -> None:
    played: list[str] = []
    session = Session(monkeypatch, settings=_settings())

    def player(wav: bytes, _volume: float) -> None:
        text = wav.decode()
        if text == "Alex: first":
            error = "synthetic device error"
            raise OSError(error)
        played.append(text)

    session.controller._player = player
    with session:
        send(session, "Alex", "first")
        send(session, "Alex", "second")
        assert wait_for(lambda: session.controller.played == 1)
    assert played == ["Alex: second"]
    assert session.controller.drop_counts == {"failed": 1}


def test_author_state_is_reset_on_new_session_and_stop_keeps_no_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Session(monkeypatch, settings=_settings())
    with session:
        send(session, "Alex", "played")
        assert wait_for(lambda: session.controller.played == 1)
        session.speakers.hold()
        send(session, "Bob", "stopped")
        assert wait_for(lambda: session.controller.active_message_id)
        send(session, "Bob", "waiting")
    assert [row.message.message for row in session.controller.spoken_history] == ["played"]
    assert session.controller._authors.completed is None
    assert session.controller._authors.projected is None
    session.speakers.free.set()
    session.chat = Chat()
    session.controller._listener_factory = lambda: session.chat
    with session:
        send(session, "Alex", "restart")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["Alex: played", "Alex: restart"]


def test_cooldown_and_pause_are_not_affected_by_author_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Session(monkeypatch, settings=_settings(cooldown_seconds=20.0)) as session:
        session.controller.pause()
        send(session, "Alex", "first")
        send(session, "Alex", "second")
        send(session, "Bob", "third")
        assert wait_for(lambda: session.controller.drop_counts.get("cooldown") == 1)
        assert session.speakers.started == []
        session.controller.resume()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["Alex: first", "Bob: third"]


@pytest.mark.parametrize("enabled", [False, True])
def test_cloud_payload_gets_name_only_with_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool,
) -> None:
    voice = "synthetic-edge"
    session = Session(monkeypatch, voice=voice, settings=_settings(announce_author=enabled))
    cloud = Engine()
    session.controller._engines["edge"] = cloud
    session.controller._live_edge_ids = frozenset({voice})
    with session:
        send(session, "Alex", "hello")
        assert wait_for(lambda: session.controller.played == 1)
    assert cloud.spoken == (["Alex: hello"] if enabled else ["hello"])
    assert session.engine.spoken == []


def test_local_voice_does_not_use_cloud_with_author_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Session(monkeypatch, settings=_settings())
    cloud = Engine()
    session.controller._engines["edge"] = cloud
    with session:
        send(session, "Alex", "hello")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.engine.spoken == ["Alex: hello"]
    assert cloud.spoken == []


@pytest.mark.parametrize("language", ["ru", "en"])
def test_old_profile_and_author_checkbox(language: str) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QLabel

    from lindoma.core.language import use_language
    from lindoma.ui.filters_section import FiltersSection

    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"filters": {"cooldown_seconds": 2, "unknown": "kept"}}', encoding="utf-8")
    before = path.read_bytes()
    use_language(language)
    section = FiltersSection()
    section.show()
    try:
        assert section.announce_author.isVisible()
        assert section.announce_author.text() == (
            "Имя при смене автора" if language == "ru" else "Name on author change"
        )
        assert not section.announce_author.isChecked()
        assert path.read_bytes() == before
        expected = "облачного голоса" if language == "ru" else "cloud voice"
        assert any(expected in label.text() for label in section.findChildren(QLabel))
        section.announce_author.click()
        section.save_button.click()
        assert load_filter_settings().announce_author
        assert json.loads(path.read_text(encoding="utf-8"))["filters"]["unknown"] == "kept"
    finally:
        section.close()


def test_diagnostics_do_not_log_added_name_even_debug_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.core import logger
    from lindoma.core.diagnostics import export_diagnostics

    settings = _settings()
    paths = current()
    update_settings(paths.settings_file, lambda data: data.update({"log_full_text": True}))
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "debug")
    logger.reset_logging()
    source = logger.configure_logging(paths)
    try:
        with Session(monkeypatch, settings=settings) as session:
            send(session, "SyntheticViewer", "hello")
            assert wait_for(lambda: session.controller.played == 1)
        assert session.speakers.finished == ["SyntheticViewer: hello"]
        destination = source.with_name("share.jsonl")
        export_diagnostics(source, destination)
        assert "SyntheticViewer" not in source.read_text(encoding="utf-8")
        assert "SyntheticViewer" not in destination.read_text(encoding="utf-8")
    finally:
        logger.reset_logging()


@pytest.mark.parametrize(
    ("mode", "enabled"),
    [
        ("change", True),
        ("never", False),
        ("always", False),
        ("invalid", False),
        (True, False),
    ],
)
def test_saved_author_mode_is_explicit_and_never_guesses_a_mode(
    mode: object,
    *,
    enabled: bool,
) -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"author_speech": mode}), encoding="utf-8")
    before = path.read_bytes()
    assert load_filter_settings().announce_author is enabled
    assert path.read_bytes() == before
