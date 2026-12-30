"""Focus mode: literal addresses, one decision at admission, no change to the queue."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from stream_session import Session, wait_for

from lindoma.chat.listeners import TwitchListener, YouTubeListener
from lindoma.chat.youtube_text import YouTubeItem
from lindoma.core import focus_mode
from lindoma.core.language import use_language
from lindoma.core.message_filters import FilterSettings
from lindoma.user_paths import current

POLICY = focus_mode.FocusSettings(
    enabled=True,
    twitch_aliases=("streamer",),
    youtube_aliases=("café",),
    prefixes=("вопрос", "ask"),
)


@pytest.mark.parametrize(
    ("platform", "text", "expected"),
    [
        ("twitch", "привет @STREAMER!", True),
        ("twitch", "@streamer", True),
        ("twitch", "ask: hello", True),
        ("youtube", "вОПРОс: привет", True),
        ("youtube", "@CAFE\u0301, привет", True),
        ("youtube", "(''@café'') hello", True),
        ("twitch", "@streamer2", False),
        ("twitch", "@streamer_name", False),
        ("twitch", "@strеamer", False),
        ("twitch", "word@streamer", False),
        ("twitch", "@streamer/path", False),
        ("twitch", "@streamer\u200bmore", False),
        ("twitch", "askew", False),
        ("twitch", "ask.net", False),
        ("twitch", "can I ask?", False),
        ("youtube", "@café-other", False),
        ("youtube", "@café.name", False),
        ("youtube", "@streamer привет", False),
        ("twitch", "https://example.test/(@streamer)", False),
        ("twitch", "mail@example%2ecom?@streamer", False),
        ("twitch", "example․com/(@streamer)", False),
    ],
)
def test_literal_addresses(platform: str, text: str, *, expected: bool) -> None:
    assert focus_mode.accepts(text, text, POLICY, platform) is expected
    assert focus_mode.accepts(text, text, replace(POLICY, enabled=False), platform)


def test_settings_are_bounded_and_do_not_change_old_profiles() -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"accent_dictionary": {"кот": "к+от"}}', encoding="utf-8")
    assert focus_mode.load() == focus_mode.FocusSettings()
    assert focus_mode.accepts("chat", "chat", focus_mode.load(), "twitch")
    focus_mode.save(POLICY)
    assert focus_mode.load() == POLICY
    saved = path.read_bytes()
    for invalid in (
        replace(POLICY, twitch_aliases=("bad alias",)),
        replace(POLICY, youtube_aliases=("@" + "а" * 31,)),
        replace(POLICY, prefixes=("a" * 33,)),
        replace(POLICY, prefixes=("q",) * 9),
        replace(POLICY, prefixes=(".*",)),
    ):
        with pytest.raises(focus_mode.InvalidFocusError):
            focus_mode.save(invalid)
        assert path.read_bytes() == saved
    assert json.loads(saved)["accent_dictionary"] == {"кот": "к+от"}
    assert not focus_mode.save(focus_mode.FocusSettings(enabled=True)).enabled


def _deliver(session: Session, platform: str, text: str) -> None:
    if platform == "twitch":
        twitch = TwitchListener()
        twitch._connected = True
        twitch.set_event_listener(session.chat.events)
        twitch._receive(SimpleNamespace(text=text, chatter=SimpleNamespace(display_name="viewer")))
    else:
        youtube = YouTubeListener()
        youtube.set_event_listener(session.chat.events)
        youtube._dispatch(YouTubeItem("synthetic-id", "viewer", text))


@pytest.mark.parametrize(("platform", "alias"), [("twitch", "@streamer"), ("youtube", "@café")])
def test_real_listener_handlers_do_not_invent_address_from_replacement(
    monkeypatch: pytest.MonkeyPatch, platform: str, alias: str
) -> None:
    focus_mode.save(POLICY)
    settings = FilterSettings(
        cooldown_seconds=0.0,
        link_mode="replace",
        swear_mode="replace",
        swear_words=["маяк"],
        swear_replacement=alias,
    )
    with Session(monkeypatch, platform=platform, settings=settings) as session:
        _deliver(session, platform, "маяк")
        _deliver(session, platform, f"https://example.test/({alias})")
        _deliver(session, platform, f"{alias} маяк")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == [f"{alias} {alias}"]
    assert session.controller.drop_counts == {"focus_filtered": 2}


@pytest.mark.parametrize(("platform", "alias"), [("twitch", "@streamer"), ("youtube", "@café")])
def test_toggle_during_synthesis_keeps_existing_fifo_and_does_not_replay(
    monkeypatch: pytest.MonkeyPatch, platform: str, alias: str
) -> None:
    session = Session(monkeypatch, platform=platform)
    session.engine.hold()
    with session:
        _deliver(session, platform, "first")
        assert wait_for(lambda: session.engine.spoken == ["first"])
        _deliver(session, platform, "second")
        assert wait_for(lambda: bool(session.controller.pending_messages))
        session.controller.set_focus(POLICY)
        _deliver(session, platform, "not addressed")
        _deliver(session, platform, f"{alias} third")
        session.controller.set_focus(replace(POLICY, enabled=False))
        _deliver(session, platform, "fourth")
        session.engine.free.set()
        assert wait_for(lambda: session.controller.played == 4)
    assert session.speakers.finished == ["first", "second", f"{alias} third", "fourth"]
    assert session.controller.drop_counts == {"focus_filtered": 1}


def test_focus_does_not_override_skip_clear_or_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    session.speakers.hold()
    focus_mode.save(POLICY)
    session.controller.set_focus(POLICY)
    with session:
        session.push("@streamer first")
        assert wait_for(lambda: session.controller.active_message_id)
        session.push("ordinary", "@streamer waiting")
        assert wait_for(lambda: bool(session.controller.pending_messages))
        current_id = session.controller.active_message_id
        assert current_id is not None
        session.controller.clear()
        assert session.controller.skip(current_id)
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.drop_counts.get("skipped") == 1)
    assert session.controller.played == 0
    assert session.controller.drop_counts.get("focus_filtered") == 1
    assert session.controller.drop_counts.get("cleared") == 1


@pytest.mark.parametrize("language", ["ru", "en"])
def test_stream_window_focus_control_and_aggregate_reason(language: str) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication

    from lindoma.ui.queue_panel import _drops_text
    from lindoma.ui.simple_mode import SimpleModeWindow

    use_language(language)
    ctl = MagicMock(running=False)
    window = SimpleModeWindow(ctl)
    window.show()
    try:
        panel = window.focus
        assert panel.toggle.isVisible()
        assert panel.toggle.text() == (
            "Только обращения ко мне" if language == "ru" else "Only messages addressed to me"
        )
        assert not panel.toggle.isChecked()
        assert not panel.toggle.isEnabled()
        panel.configure.click()
        QApplication.processEvents()
        assert panel.editor.isVisible()
        panel.twitch.setText("streamer, @spare")
        panel.save.click()
        assert panel.toggle.isEnabled()
        panel.toggle.click()
        assert panel.toggle.isChecked()
        assert focus_mode.load().enabled
        ctl.set_focus.assert_called_with(focus_mode.load())
        window._platform_combo.setCurrentIndex(1)
        assert not panel.toggle.isEnabled()
        assert not panel.toggle.isChecked()
        assert ("не мне" if language == "ru" else "not addressed to me") in _drops_text(
            {"focus_filtered": 3},
            2,
        )
    finally:
        window.close()


def test_focus_toggle_keeps_age_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=20.0)
    with Session(monkeypatch, settings=settings) as session:
        session.controller.pause()
        session.push("queued while off")
        assert wait_for(lambda: bool(session.controller.pending_messages))
        session.controller.set_focus(POLICY)
        # Recheck the waiting item's age without depending on the machine's speed.
        settings.max_message_age_s = 1e-9
        session.controller.resume()
        assert wait_for(lambda: session.controller.drop_counts.get("stale") == 1)
    assert session.speakers.finished == []
    assert session.controller.drop_counts == {"stale": 1}


def test_focus_discard_exports_reason_without_message_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.core import logger
    from lindoma.core.diagnostics import export_diagnostics
    from lindoma.core.runtime import SimpleModeController

    paths = current()
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file.write_text('{"log_full_text": true}', encoding="utf-8")
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "debug")
    logger.reset_logging()
    source = logger.configure_logging(paths)
    try:
        ctl = SimpleModeController(engines={})
        ctl.set_focus(POLICY)
        assert ctl._filter_text("SyntheticViewer", "unique synthetic text") is None
        destination = source.with_name("share.jsonl")
        export_diagnostics(source, destination)
        exported = destination.read_text(encoding="utf-8")
        assert any(
            json.loads(line).get("reason") == "focus_filtered" for line in exported.splitlines()
        )
        for content in (source.read_text(encoding="utf-8"), exported):
            assert "SyntheticViewer" not in content
            assert "unique synthetic text" not in content
    finally:
        logger.reset_logging()
