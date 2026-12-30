"""Rule 17: author announcements take precedence over grouping for the whole session."""

from __future__ import annotations

from dataclasses import replace

import pytest
from stream_session import Session, wait_for
from test_author_announcements import send

from lindoma.core.message_filters import FilterSettings, load_filter_settings, save_filter_settings
from lindoma.core.queue_settings import QueueSettings, load_queue_settings, save_queue_settings


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_author_names_override_grouping_without_changing_saved_preference(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    save_queue_settings(QueueSettings(group_duplicates=True, group_window_s=3))
    save_filter_settings(FilterSettings(announce_author=True, cooldown_seconds=0.0))
    with Session(monkeypatch, platform=platform, settings=load_filter_settings()) as session:
        session.speakers.hold()
        send(session, "starter", "hold")
        assert wait_for(lambda: session.speakers.started)
        send(session, "alice", "same")
        send(session, "bob", "same")
        assert wait_for(lambda: len(session.controller.pending_messages) == 3)
        assert [m.group_count for m in session.controller.pending_messages] == [1, 1, 1]
        assert not session.controller.drop_counts
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 3)
    assert session.speakers.finished == ["starter: hold", "alice: same", "bob: same"]
    assert load_queue_settings().group_duplicates
    assert load_filter_settings().announce_author

    save_filter_settings(replace(load_filter_settings(), announce_author=False))
    with Session(monkeypatch, platform=platform, settings=load_filter_settings()) as session:
        session.speakers.hold()
        send(session, "starter", "hold")
        assert wait_for(lambda: session.speakers.started)
        send(session, "alice", "same")
        send(session, "bob", "same")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        assert [m.group_count for m in session.controller.pending_messages] == [1, 2]
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["hold", "same"]
    assert load_queue_settings().group_duplicates
    assert not load_filter_settings().announce_author


@pytest.mark.parametrize("language", ["ru", "en"])
def test_both_saved_preferences_and_the_priority_notice(language: str) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QLabel

    from lindoma.core.language import use_language
    from lindoma.ui.filters_section import FiltersSection
    from lindoma.ui.performance_section import PerformanceSection

    use_language(language)
    filters = FiltersSection()
    queue = PerformanceSection()
    try:
        filters.announce_author.click()
        filters.save_button.click()
        queue.group_duplicates.click()
        queue.save_button.click()
        assert load_filter_settings().announce_author
        assert load_queue_settings().group_duplicates
        text = "при озвучке имени автора" if language == "ru" else "while author names are spoken"
        assert any(text in label.text() for label in queue.findChildren(QLabel))
    finally:
        filters.close()
        queue.close()
