"""Exercise the incoming handler, real worker, playback, and author visibility."""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from unittest.mock import Mock

import pytest

from lindoma.chat.listeners import ChatMessage
from lindoma.core import author_speech
from lindoma.core.focus_mode import FocusSettings
from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import StreamOptions

VOICE = "silero_ru_baya"


def _controller(mode, *, filters=None, engine="piper", voice="ru_RU-irina-medium", platform="twitch", depth=3):
    c = SimpleModeController(
        engines={engine: Mock()}, filter_settings=filters or FilterSettings(cooldown_seconds=0),
        platform=platform,
    )
    c.options = StreamOptions(depth=depth)
    c._engine_name, c._voice_id = engine, voice
    c._author_mode = mode
    c._log = Mock()
    calls, played = [], []

    def synth(text, chosen):
        calls.append((text, chosen))
        return text.encode(), False

    c._synthesize = synth
    c._play_current = lambda wav: played.append(wav.decode())
    return c, calls, played


async def _drive(c, rows):
    q = asyncio.Queue()
    handler = c._make_handler(q)
    for user, text in rows:
        handler(ChatMessage(user, text, datetime.now(timezone.utc), c._platform))
    q.put_nowait(None)
    return await c._worker(q, c._voice_id, asyncio.Event())


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,expect", [
    ("never", ["привет", "снова", "пока"]),
    ("always", ["Алиса: привет", "Алиса: снова", "Борис: пока"]),
    ("change", ["Алиса: привет", "снова", "Борис: пока"]),
])
@pytest.mark.parametrize("platform", ["twitch", "youtube"])
async def test_modes_worker_and_history(mode, expect, platform):
    c, calls, played = _controller(mode, platform=platform)
    assert await _drive(c, [("Алиса", "привет"), ("Алиса", "снова"), ("Борис", "пока")]) == 3
    assert played == expect
    assert [m.message for m in c.played_history] == ["привет", "снова", "пока"]
    assert [m.user for m in c.played_history] == ["Алиса", "Алиса", "Борис"]
    assert all(v == c._voice_id for _, v in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["always", "change"])
async def test_author_names_preserve_distinct_viewers_even_with_chorus_enabled(mode):
    c, calls, played = _controller(mode)
    c.options = StreamOptions(group_duplicates=True)
    c.set_focus(FocusSettings(enabled=True, prefixes=("ведущий",)))
    rows = [("Алиса", "ведущий привет"), ("Борис", "ведущий привет"), ("Вера", "обычный чат")]
    assert await _drive(c, rows) == 2
    assert played == ["Алиса: ведущий привет", "Борис: ведущий привет"]
    assert [m.user for m in c.played_history] == ["Алиса", "Борис"]
    assert c.drop_counts == {"focus_filtered": 1}
    assert not c._chorus.candidates
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_never_mode_retains_chorus_behavior_and_author_mask_is_omitted():
    c, _, played = _controller("never")
    c.options = StreamOptions(group_duplicates=True)
    assert await _drive(c, [("Алиса", "привет"), ("Борис", "привет")]) == 1
    assert played == ["привет"] and c.drop_counts == {"duplicate_grouped": 1}
    filters = FilterSettings(cooldown_seconds=0, swear_words=["marker"],
                             match_disguised_words=True, match_extended_disguises=True)
    c, _, played = _controller("always", filters=filters)
    c.options = StreamOptions(group_duplicates=True)
    assert await _drive(c, [("m4rker", "привет"), ("Борис", "привет")]) == 2
    assert played == ["привет", "Борис: привет"]


@pytest.mark.asyncio
async def test_skip_invalidates_same_author_prefetch():
    c, calls, played = _controller("change")
    ready = threading.Event()
    old = c._synthesize

    def synth(text, voice):
        if text == "вторая":
            ready.set()
        return old(text, voice)

    def player(wav):
        played.append(wav.decode())
        if len(played) == 1:
            assert ready.wait(2)
            assert c.skip()

    c._synthesize = synth
    c._play_current = player
    assert await _drive(c, [("Алиса", "первая"), ("Алиса", "вторая"), ("Алиса", "третья")]) == 2
    assert played == ["Алиса: первая", "Алиса: вторая", "третья"]
    assert ("вторая", c._voice_id) in calls  # Speculated that the first completed.
    assert [m.message for m in c.played_history] == ["вторая", "третья"]


@pytest.mark.asyncio
async def test_success_reuses_speculative_result_and_new_session_announces():
    c, calls, played = _controller("change")
    ready = threading.Event()
    old = c._synthesize

    def synth(text, voice):
        if text == "два":
            ready.set()
        return old(text, voice)

    def player(wav):
        played.append(wav.decode())
        if len(played) == 1:
            assert ready.wait(2)

    c._synthesize = synth
    c._play_current = player
    assert await _drive(c, [("Алиса", "один"), ("Алиса", "два")]) == 2
    assert played == ["Алиса: один", "два"]
    assert len(calls) == 2
    assert await _drive(c, [("Алиса", "три")]) == 1
    assert played[-1] == "Алиса: три"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["skip", "replace"])
async def test_unsafe_author_omitted_but_content_policy_authoritative(mode):
    settings = FilterSettings(cooldown_seconds=0, swear_words=["Маркер"], swear_mode=mode,
                              swear_replacement="скрыто")
    c, _, played = _controller("always", filters=settings)
    rows = [
        ("Маркер", "сообщение"), ("name@example.test", "сообщение"), ("<voice>", "сообщение"),
        ("А" * 49, "сообщение"), ("А\u200bлиса", "сообщение"),
        ("Алиса", "Маркер"),
    ]
    assert await _drive(c, rows) == (5 if mode == "skip" else 6)
    assert played[:5] == ["сообщение"] * 5
    if mode == "replace":
        assert played[-1] == "Алиса: скрыто"


@pytest.mark.asyncio
async def test_limit_does_not_truncate_name_or_suppress_next_announcement():
    c, _, played = _controller("change", filters=FilterSettings(cooldown_seconds=0, stream_text_limit=15))
    assert await _drive(c, [("Алиса", "очень длинный"), ("Алиса", "привет"), ("Алиса", "пока")]) == 3
    assert played == ["очень длинный", "Алиса: привет", "пока"]


@pytest.mark.asyncio
async def test_real_silero_frontend_moderates_transformation_and_preserves_mentions():
    c, _, played = _controller("always", engine="silero", voice=VOICE,
                                filters=FilterSettings(cooldown_seconds=0))
    assert await _drive(c, [("Alex42", "@Mira привет"), ("Ёж", "пока"), ("bad@example.test", "число 5")]) == 3
    assert "Alex" not in played[0] and "сорок два" in played[0] and "Для Mira" in played[0]
    assert played[1] == "Ёж: пока"
    assert played[2] == "число пять"
    assert c.played_history[0].message == "@Mira привет"

    blocked, _, safe = _controller("always", engine="silero", voice=VOICE,
        filters=FilterSettings(cooldown_seconds=0, swear_words=["сорок два"]))
    assert await _drive(blocked, [("Alex42", "привет")]) == 1
    assert safe == ["привет"]


@pytest.mark.asyncio
async def test_cloud_dispatch_requires_opt_in_and_never_sends_email():
    c, calls, played = _controller("never", engine="edge", voice="en-US-Test")
    assert await _drive(c, [("Alice", "hello")]) == 1
    assert calls == [("hello", "en-US-Test")]
    c._author_mode = "always"
    assert await _drive(c, [("Alice", "hello"), ("bad@example.test", "hi")]) == 2
    assert played == ["hello", "Alice: hello", "hi"]


def test_composed_filter_rejects_new_match_in_either_policy():
    for mode in ("skip", "replace"):
        checker = MessageFilter(FilterSettings(swear_words=["Алиса: привет"], swear_mode=mode,
                                               swear_replacement="скрыто"))
        assert author_speech.compose("привет", "Алиса", "ru-voice", checker,
                                     platform="twitch", limit=100, silero=False) is None


def test_setting_persistence_and_safe_default(tmp_path: Path) -> None:
    from lindoma.ui.author_settings import AuthorSpeechSettings
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"another_setting": 3, "author_speech": True}), encoding="utf8")
    assert author_speech.load(path) == "never"
    settings = AuthorSpeechSettings(settings_path=path)
    assert settings.mode.currentData() == "never"
    assert settings.mode.accessibleName()
    settings.mode.setCurrentIndex(settings.mode.findData("change"))
    settings.save.click()
    assert json.loads(path.read_text()) == {"another_setting": 3, "author_speech": "change"}
    reopened = AuthorSpeechSettings(settings_path=path)
    assert reopened.mode.currentData() == "change"
    reopened.close()
    settings.close()


@pytest.mark.asyncio
async def test_voice_change_and_pause_keep_completed_author():
    c, calls, played = _controller("change", engine="silero", voice=VOICE)
    c._thread = threading.current_thread()
    def play(wav):
        played.append(wav.decode())
        if len(played) == 1:
            assert c.request_voice("silero_ru_aidar")
            c.pause()
            threading.Timer(.03, c.resume).start()

    c._play_current = play
    assert await _drive(c, [("Алиса", "первая"), ("Алиса", "вторая"), ("Борис", "третья")]) == 3
    assert played == ["Алиса: первая", "вторая", "Борис: третья"]
    assert calls[-1] == ("Борис: третья", "silero_ru_aidar")


@pytest.mark.asyncio
async def test_stop_mid_playback_does_not_complete_author_or_history():
    c, _, played = _controller("change")
    def player(wav):
        played.append(wav.decode())
        c.stop()

    c._play_current = player
    assert await _drive(c, [("Алиса", "первая"), ("Алиса", "вторая")]) == 0
    assert not c.played_history and c._last_spoken_author is None
    assert played == ["Алиса: первая"]


@pytest.mark.asyncio
async def test_blocked_body_does_not_affect_next_authors():
    c, _, played = _controller("change", filters=FilterSettings(cooldown_seconds=0, swear_words=["маркер"]))
    assert await _drive(c, [("Алиса", "первая"), ("Борис", "маркер"), ("Алиса", "вторая"), ("Борис", "третья")]) == 3
    assert played == ["Алиса: первая", "вторая", "Борис: третья"]


def test_platform_names_are_distinct_and_unsupported_script_omitted():
    assert author_speech.identity("twitch", "Alice") != author_speech.identity("youtube", "Alice")
    assert author_speech.identity("twitch", "Alice") == author_speech.identity("twitch", "ALICE")
    assert author_speech.compose("привет", "Алиса日本", VOICE, MessageFilter(FilterSettings()),
                                  platform="youtube", limit=100, silero=True) is None
