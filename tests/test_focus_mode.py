"""Focus classifies only new, genuinely addressed and moderated messages."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lindoma.core import focus_mode as f
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import AgeClock, StreamOptions


def policy(*, enabled=True, twitch=("alex",), youtube=("alex", "мирa", "café"), prefixes=("ask", "стример")):
    return f.FocusSettings(enabled=enabled, twitch_aliases=twitch, youtube_aliases=youtube, prefixes=prefixes)


def controller(platform="twitch", selected=None, **kwargs):
    filters = {"cooldown_seconds": 0, "stream_text_limit": 1000, **kwargs}
    c = SimpleModeController(engines={"piper": Mock()}, platform=platform, filter_settings=FilterSettings(**filters))
    c._engine_name, c._voice_id = "piper", "ru_RU-irina-medium"
    c.options = StreamOptions(depth=0)
    c._log = Mock()
    c._render_stream = Mock(return_value=(b"test audio", False))
    c._play_current = Mock()
    if selected is not None:
        c.set_focus(selected)
    return c


def msg(text, user="synthetic", spans=()):
    return SimpleNamespace(message=text, user=user, mention_spans=spans)


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
@pytest.mark.parametrize("text", [
    "@Alex привет!", "do you know, @ALEX?", "@Mira, @Alex, привет!",
    "ask: вопрос", "ASK hello", "стример, привет!", "( @Alex )",
])
def test_exact_alias_or_leading_prefix(platform, text):
    assert f.matches(text, policy(), platform=platform)


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
@pytest.mark.parametrize("text", [
    "Alex hello", "@Alexander hello", "x@Alex hello", "@@Alex hello",
    "asking: hello", "can you ask: hello", "друг стример, привет!", "plain chat",
    "viewer@example.test", "https://example.test/@Alex", "before @Alex@example.test",
    "@Alex/another", "@" + "Alex" * 300,
])
def test_near_misses_malformed_boundaries_urls_and_email(platform, text):
    assert not f.matches(text, policy(), platform=platform)


def test_platform_separation_and_nfc():
    s = policy(twitch=("streamer",), youtube=("café", "мира"), prefixes=())
    assert f.matches("@Streamer hi", s, platform="twitch")
    assert not f.matches("@Streamer hi", s, platform="youtube")
    assert f.matches("@CAFÉ hello", s, platform="youtube")
    assert f.matches("@Cafe\u0301 hello", s, platform="youtube")
    assert f.matches("@Мира привет!", s, platform="youtube")
    assert not f.matches("@Мира привет!", s, platform="twitch")


def test_default_and_unconfigured_never_drop_ordinary_speech():
    assert not f.FocusSettings().enabled
    assert f.matches("ordinary message", f.FocusSettings(), platform="twitch")
    no_yt = policy(twitch=("alex",), youtube=(), prefixes=())
    assert no_yt.configured_for("twitch")
    assert not no_yt.configured_for("youtube")
    assert f.matches("ordinary message", no_yt, platform="youtube")
    assert f.matches("ordinary message", policy(enabled=False), platform="twitch")
    c = controller()
    q = asyncio.Queue()
    c._make_handler(q)(msg("ordinary message"))
    assert q.get_nowait()[1] == "ordinary message"
    assert c.drop_counts == {}


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_moderation_skip_is_authoritative_and_preserves_full_message_limit(platform):
    c = controller(platform, selected=policy(), swear_words=["fixtureblock"],
                   link_mode="skip", stream_text_limit=25)
    q = asyncio.Queue()
    feed = c._make_handler(q)
    feed(msg("@Alex hello ordinary filler fixtureblock", user="a"))
    feed(msg("@Alex hello viewer@example.test", user="b"))
    feed(msg("unaddressed text", user="c"))
    assert q.empty()
    assert c.drop_counts == {"blocked_word": 1, "link": 1, "focus_filtered": 1}
    assert "fixtureblock" not in str(c._log.mock_calls)
    assert "viewer@example.test" not in str(c._log.mock_calls)


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_replacement_cannot_inject_address_but_preserves_intentionally_addressed(platform):
    c = controller(platform, selected=policy(), swear_words=["fixtureblock"],
                   swear_mode="replace", swear_replacement="ask", link_mode="replace")
    q = asyncio.Queue()
    feed = c._make_handler(q)
    feed(msg("ordinary fixtureblock", user="a"))
    feed(msg("@Alex fixtureblock", user="b"))
    feed(msg("viewer+tag@example.test https://example.test/@Alex", user="c"))
    feed(msg("@Alex hi viewer@example.test", user="d"))
    accepted = [q.get_nowait()[1], q.get_nowait()[1]]
    assert q.empty() and c.drop_counts == {"focus_filtered": 2}
    assert "fixtureblock" not in accepted[0] and "ask" in accepted[0]
    assert accepted[1] == "@Alex hi ссылка"
    assert [m.message for m in c.pending_messages] == accepted


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_focus_before_cutoff_matches_late_genuine_alias_and_never_consumes_skipped_cooldown(platform):
    c = controller(platform, selected=policy(), stream_text_limit=12, cooldown_seconds=100)
    q = asyncio.Queue()
    feed = c._make_handler(q)
    feed(msg("ordinary", user="same"))
    feed(msg("hello friend @Alex!", user="same"))
    feed(msg("@Alex another", user="same"))
    assert q.get_nowait()[1] == "hello friend"
    assert q.empty()
    assert c.drop_counts == {"focus_filtered": 1, "cooldown": 1}


def test_toggle_snapshot_captured_on_arrival_even_before_owner_loop_runs():
    c = controller(selected=policy(enabled=False))
    q = asyncio.Queue()
    scheduled = []
    c._queue = q
    c._loop = Mock()
    c._loop.is_running.return_value = True
    c._loop.call_soon_threadsafe.side_effect = lambda fn, *args: scheduled.append((fn, args))
    feed = c._make_handler(q)
    feed(msg("old unaddressed", user="before"))
    c.set_focus(policy())
    feed(msg("new unaddressed", user="reject"))
    feed(msg("@Alex hi", user="accept"))
    c.set_focus(policy(enabled=False))
    feed(msg("latest unaddressed", user="after"))
    assert q.empty()
    for fn, args in scheduled:
        fn(*args)
    assert [item.message for item in c.pending_messages] == ["old unaddressed", "@Alex hi", "latest unaddressed"]
    assert c.drop_counts == {"focus_filtered": 1}
    assert [q.get_nowait()[0] for _ in range(3)] == ["before", "accept", "after"]


def test_toggle_preserves_queued_items_during_pause_and_original_ttl():
    c = controller(selected=policy(enabled=False), max_message_age_s=2)
    now = [0.0]
    c._age_clock = AgeClock(clock=lambda: now[0])
    q = asyncio.Queue()
    feed = c._make_handler(q)
    feed(msg("old message", user="old"))
    mid = c.pending_messages[0].message_id
    now[0] = 1.0
    c.pause()
    c.set_focus(policy())
    now[0] = 100.0
    feed(msg("plain while paused", user="drop"))
    feed(msg("@Alex paused", user="new"))
    assert c.paused and not c._expired(mid)
    assert [item.user for item in c.pending_messages] == ["old", "new"]
    c.resume()
    now[0] = 101.5
    assert c._expired(mid)
    assert not c._expired(c.pending_messages[1].message_id)
    assert c.drop_counts == {"focus_filtered": 1}
    c.clear()
    assert not c.pending_messages
    assert c.drop_counts == {"focus_filtered": 1, "cleared": 2}


def test_toggle_during_worker_delivery_keeps_fifo_and_never_replays():
    c = controller(selected=policy(enabled=False))
    q = asyncio.Queue()
    feed = c._make_handler(q)
    feed(msg("first", user="a"))
    feed(msg("already queued", user="b"))
    feed(msg("also queued", user="c"))
    async def drive():
        loop = asyncio.get_running_loop()
        # Real playback executes in a worker thread. Schedule new arrivals in
        # the owner loop without mutating the FIFO from that thread.
        def playback(_wav):
            if c._play_current.call_count == 1:
                c.set_focus(policy())
                loop.call_soon_threadsafe(feed, msg("not addressed", user="drop"))
                loop.call_soon_threadsafe(feed, msg("@Alex new", user="new"))
                loop.call_soon_threadsafe(q.put_nowait, None)
        c._play_current.side_effect = playback
        return await asyncio.wait_for(c._worker(q, c._voice_id, asyncio.Event()), timeout=3)
    assert asyncio.run(drive()) == 4
    assert [item.user for item in c.played_history] == ["a", "b", "c", "new"]
    assert c._play_current.call_count == 4
    assert c.drop_counts == {"focus_filtered": 1}


def test_stopped_session_rejects_further_even_addressed_arrivals():
    c = controller(selected=policy())
    q = asyncio.Queue()
    c._queue = q
    scheduled = []
    c._loop = Mock()
    c._loop.is_running.return_value = True
    c._loop.call_soon_threadsafe.side_effect = lambda fn, *args: scheduled.append((fn, args))
    feed = c._make_handler(q)
    feed(msg("@Alex before", user="a"))
    fn, args = scheduled.pop(0)
    fn(*args)
    assert [item.user for item in c.pending_messages] == ["a"]
    c.stop()
    feed(msg("@Alex after", user="b"))
    # Only the normal stop callback is queued; the new arrival is discarded
    # immediately rather than added to either the owner loop or speech queue.
    assert len(scheduled) == 1 and scheduled[0][0] == c._request_stop
    assert [item.user for item in c.pending_messages] == ["a"]
    assert q.qsize() == 1


def test_profile_default_atomic_update_and_empty_disable(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"unrelated": {"value": 42}}), encoding="utf-8")
    assert f.load(path) == f.FocusSettings()
    saved = f.save(policy(), path)
    assert f.load(path) == saved and saved.enabled
    assert json.loads(path.read_text(encoding="utf-8"))["unrelated"] == {"value": 42}
    cleared = f.save(f.FocusSettings(enabled=True), path)
    assert not cleared.enabled and not f.load(path).enabled


@pytest.mark.parametrize("invalid", [
    f.FocusSettings(enabled=True, twitch_aliases=("a" * 1000,)),
    f.FocusSettings(enabled=True, twitch_aliases=("https://example.test/",)),
    f.FocusSettings(enabled=True, youtube_aliases=("viewer@example.test",)),
    f.FocusSettings(enabled=True, prefixes=("a" * 1000,)),
    f.FocusSettings(enabled=True, twitch_aliases=tuple(f"user{i}" for i in range(1000))),
])
def test_settings_reject_invalid_unbounded_patterns(tmp_path, invalid):
    path = tmp_path / "settings.json"
    with pytest.raises(ValueError):
        f.save(invalid, path)


def test_trusted_metadata_never_manufactures_address_and_valid_fragment_matches():
    selected = policy()
    assert f.matches("@Alex привет", selected, platform="twitch", trusted=((0, 5),))
    assert not f.matches("@Alexander привет", selected, platform="twitch", trusted=((0, 5),))
    assert not f.matches("viewer@example.test", selected, platform="twitch", trusted=((6, 14),))
    assert not f.matches("plain", selected, platform="twitch", trusted=((0, 5),))
    assert not f.matches("https://example.test/@Alex", selected, platform="twitch", trusted=((21, 26),))


def test_skip_current_is_unchanged_by_focus_toggle():
    import threading
    c = controller(selected=policy(enabled=False))
    q = asyncio.Queue()
    feed = c._make_handler(q)
    feed(msg("first", user="a"))
    feed(msg("second", user="b"))
    first, second = [item.message_id for item in c.pending_messages]
    cancel = threading.Event()
    with c._pending_lock:
        c._active_message_id = first
        c._clip_cancel = cancel
        c._inflight_message = c._pending[first]
    c.set_focus(policy())
    assert not c.skip_current(second) and not cancel.is_set()
    assert c.skip_current(first) and cancel.is_set()
    assert not c.skip_current(first)
    assert c.pending_messages[-1].message_id == second


def test_unicode_casefold_roundtrip_preserves_nfc_presentation_and_deduplicates(tmp_path):
    path = tmp_path / "settings.json"
    entered = f.FocusSettings(enabled=True, twitch_aliases=("@Alex", "ALEX"),
                              youtube_aliases=("Straße", "STRASSE", "Cafe\u0301", "CAFÉ"),
                              prefixes=("Frage", "FRAGE"))
    saved = f.save(entered, path)
    assert saved.twitch_aliases == ("Alex",)
    assert saved.youtube_aliases == ("Straße", "Café")
    assert saved.prefixes == ("Frage",)
    assert f.load(path) == saved
    assert f.save(saved, path) == saved
    assert f.matches("@STRASSE hello", saved, platform="youtube")
    assert f.matches("@Cafe\u0301 hello", saved, platform="youtube")
    assert f.matches("@ALEX hello", saved, platform="twitch")
    assert f.matches("FRAGE: hello", saved, platform="youtube")


def test_residual_url_fragments_and_dotted_prefix_cannot_address() -> None:
    configured = f.FocusSettings(enabled=True, twitch_aliases=("Alex",),
                                 prefixes=("custom", "example.test"))
    for text in ("custom://opaque?@Alex", "example.test?@Alex", "example.test next"):
        assert not f.matches(text, configured, platform="twitch")
    assert f.matches("custom: hello @Alex", configured, platform="twitch")


def test_focus_diagnostic_count_retains_no_source_content() -> None:
    from lindoma.core.diagnostics import _safe_event
    event = _safe_event({"event": "system_health", "user": "viewer",
                         "text": "example", "dropped_by_reason": {
                             "focus_filtered": 4, "queue_full": 2, "unexpected private": 3}})
    assert event is not None
    assert event["dropped_by_reason"] == {"focus_filtered": 4, "queue_full": 2}
    assert "viewer" not in str(event) and "example" not in str(event)
